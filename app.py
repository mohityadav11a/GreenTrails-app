import os
import requests
import click
from math import radians, sin, cos, sqrt, atan2
from flask import Flask, request, jsonify, render_template, redirect, url_for, flash
from flask_caching import Cache
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, current_user, login_required
from werkzeug.security import generate_password_hash, check_password_hash
from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, SubmitField
from wtforms.validators import DataRequired, Email, EqualTo, ValidationError
import openrouteservice
from openrouteservice import exceptions as ors_exceptions
from shapely.geometry import Point, Polygon

# --- App & DB Configuration ---
app = Flask(__name__, instance_relative_config=True)
app.config.from_mapping(
    SECRET_KEY=os.environ.get('SECRET_KEY', 'dev'), # Loads from environment variable
    SQLALCHEMY_DATABASE_URI='sqlite:///greentrails.db',
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    CACHE_TYPE="SimpleCache",
    CACHE_DEFAULT_TIMEOUT=3600
)

# Ensure the instance folder exists for the database
try:
    os.makedirs(app.instance_path)
except OSError:
    pass

db = SQLAlchemy(app)
cache = Cache(app)
login_manager = LoginManager(app)
login_manager.login_view = 'login'

# --- Database Models ---
class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(128))
    stats = db.relationship('UserStat', backref='user', lazy='dynamic', cascade="all, delete-orphan")

    def set_password(self, password): self.password_hash = generate_password_hash(password)
    def check_password(self, password): return check_password_hash(self.password_hash, password)

class UserStat(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    distance_m = db.Column(db.Float, nullable=False)
    greenness_percent = db.Column(db.Float, nullable=False)
    pollution_score = db.Column(db.Float, nullable=False)
    co2_emissions_grams = db.Column(db.Float, nullable=False)
    travel_mode = db.Column(db.String(50), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

# --- Forms ---
class RegistrationForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired()])
    email = StringField('Email', validators=[DataRequired(), Email()])
    password = PasswordField('Password', validators=[DataRequired()])
    password2 = PasswordField('Repeat Password', validators=[DataRequired(), EqualTo('password', message='Passwords must match')])
    submit = SubmitField('Register')
    def validate_username(self, username):
        if User.query.filter_by(username=username.data).first(): raise ValidationError('This username is already taken.')
    def validate_email(self, email):
        if User.query.filter_by(email=email.data).first(): raise ValidationError('This email address is already in use.')

class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired()])
    password = PasswordField('Password', validators=[DataRequired()])
    submit = SubmitField('Sign In')

# --- Constants & API Keys ---
ORS_API_KEY = os.environ.get('ORS_API_KEY', '').strip()
AQICN_API_KEY = os.environ.get('AQICN_API_KEY', '').strip()
TOMORROW_API_KEY = os.environ.get('TOMORROW_API_KEY', '').strip()
WIDE_BBOX_NCR = "28.1,76.2,29.3,78.2"

# --- Helper Functions ---
def _parse_station_data(s):
    try:
        aqi_val = s.get('aqi')
        if aqi_val == '-' or not aqi_val: return None
        return {'lat': float(s.get('lat')), 'lon': float(s.get('lon')), 'aqi': float(aqi_val), 'name': s.get('station', {}).get('name', 'Unknown')}
    except (ValueError, TypeError, AttributeError): return None
def haversine_distance(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2)**2
    c = 2 * atan2(sqrt(a), sqrt(1 - a))
    return R * c
def osm_to_geojson(osm_data):
    features = []
    for el in osm_data.get('elements', []):
        if el['type'] == 'way' and 'geometry' in el:
            features.append({'type': 'Feature', 'geometry': { 'type': 'Polygon', 'coordinates': [[(node['lon'], node['lat']) for node in el['geometry']]] }, 'properties': el.get('tags', {})})
    return {'type': 'FeatureCollection', 'features': features}
def get_grade_from_score(score):
    if score >= 0.9: return 'A+'
    if score >= 0.8: return 'A'
    if score >= 0.7: return 'B'
    if score >= 0.6: return 'C'
    if score >= 0.5: return 'D'
    return 'F'
@cache.cached(timeout=3600, key_prefix='all_stations')
def fetch_aqicn_stations():
    if not AQICN_API_KEY: return None
    url = f"https://api.waqi.info/v2/map/bounds?latlng={WIDE_BBOX_NCR}&token={AQICN_API_KEY}"
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        payload = r.json()
        if payload.get('status') != 'ok': return None
        stations = [_parse_station_data(s) for s in payload.get('data', [])]
        return [s for s in stations if s is not None]
    except requests.RequestException as e:
        app.logger.error(f"AQICN fetch error: {e}")
        return None
def get_routes_from_ors(start, end, profile='driving-car'):
    if not ORS_API_KEY: return None
    client = openrouteservice.Client(key=ORS_API_KEY)
    coords = [(start['lng'], start['lat']), (end['lng'], end['lat'])]
    try:
        return client.directions(coordinates=coords, profile=profile, format='geojson', alternative_routes={'target_count': 3})
    except ors_exceptions.ApiError as e:
        app.logger.error(f"ORS API error: {e}")
        return None
def idw_interpolated_aqi(lat, lon, stations):
    if not stations: return None
    neighbors = sorted(stations, key=lambda s: haversine_distance(lat, lon, s['lat'], s['lon']))
    nearest = neighbors[:3]
    if haversine_distance(lat, lon, nearest[0]['lat'], nearest[0]['lon']) == 0: return float(nearest[0]['aqi'])
    w_sum, w_val_sum = 0.0, 0.0
    for s in nearest:
        d = haversine_distance(lat, lon, s['lat'], s['lon'])
        if d == 0: continue
        w = 1.0 / (d**2)
        w_sum += w
        w_val_sum += s['aqi'] * w
    return float(w_val_sum / w_sum) if w_sum > 0 else None
def calculate_pollution_score(geometry, stations):
    coords = geometry.get('coordinates', [])
    if not coords: return None
    aqi_values = [idw_interpolated_aqi(c[1], c[0], stations) for i, c in enumerate(coords) if i % 15 == 0]
    valid_aqi = [v for v in aqi_values if v is not None]
    return sum(valid_aqi) / len(valid_aqi) if valid_aqi else None
def calculate_greenness(route_geometry, eco_zones):
    PROXIMITY_THRESHOLD_METERS = 50
    DEGREE_TO_METER_APPROX = 111139
    if not eco_zones or not eco_zones.get('features'): return 0.0
    try:
        zone_polygons = [Polygon(zone['geometry']['coordinates'][0]) for zone in eco_zones['features']]
        if not zone_polygons: return 0.0
        route_points = [Point(p) for i, p in enumerate(route_geometry) if i % 15 == 0]
        if not route_points: return 0.0
        green_points_count = 0
        for point in route_points:
            min_dist_to_any_zone = min(point.distance(zone) for zone in zone_polygons)
            if (min_dist_to_any_zone * DEGREE_TO_METER_APPROX) < PROXIMITY_THRESHOLD_METERS:
                green_points_count += 1
        return (green_points_count / len(route_points)) * 100
    except Exception as e:
        app.logger.error(f"Shapely proximity calculation error: {e}")
        return 0.0
def calculate_co2_emissions(distance_m, travel_mode):
    CO2_PER_KM_CAR = 120
    if travel_mode == 'driving-car':
        return (distance_m / 1000) * CO2_PER_KM_CAR
    return 0.0
def rank_routes(ors_geojson, stations, eco_zones, travel_mode):
    routes = []
    for feat in ors_geojson.get('features', []):
        summary = feat.get('properties', {}).get('summary', {})
        pollution = calculate_pollution_score(feat.get('geometry'), stations)
        if pollution:
            distance_m = summary.get('distance', 0)
            routes.append({
                'geometry': feat['geometry']['coordinates'],
                'distance_m': distance_m,
                'duration_s': summary.get('duration', 0),
                'pollution_score': round(pollution, 2),
                'greenness_percent': round(calculate_greenness(feat['geometry']['coordinates'], eco_zones), 1),
                'co2_emissions_grams': round(calculate_co2_emissions(distance_m, travel_mode), 1)
            })
    if not routes: return None
    
    p_min, p_max = min(r['pollution_score'] for r in routes), max(r['pollution_score'] for r in routes)
    g_min, g_max = min(r['greenness_percent'] for r in routes), max(r['greenness_percent'] for r in routes)
    d_min, d_max = min(r['distance_m'] for r in routes), max(r['distance_m'] for r in routes)
    def norm_pollution(v): return (v - p_min) / (p_max - p_min) if (p_max - p_min) != 0 else 0
    def norm_greenness(v): return 1 - ((v - g_min) / (g_max - g_min) if (g_max - g_min) != 0 else 0)
    def norm_distance(v): return (v - d_min) / (d_max - d_min) if (d_max - d_min) != 0 else 0
    
    for r in routes:
        clean_score = 0.7 * norm_pollution(r['pollution_score']) + 0.3 * norm_greenness(r['greenness_percent'])
        r['balanced_score'] = 0.5 * norm_distance(r['distance_m']) + 0.5 * clean_score
        r['green_score_grade'] = get_grade_from_score(1 - clean_score)
    
    final = {
        'Shortest': min(routes, key=lambda r: r['distance_m']),
        'Cleanest': min(routes, key=lambda r: (0.7 * norm_pollution(r['pollution_score']) + 0.3 * norm_greenness(r['greenness_percent']))),
        'Balanced': min(routes, key=lambda r: r['balanced_score'])
    }
    unique_routes = {}
    for name, route_data in final.items():
        route_key = (route_data['distance_m'], route_data['duration_s'])
        if route_key not in unique_routes:
            unique_routes[route_key] = {'name': name, **route_data}
    return list(unique_routes.values())

# --- App Routes ---
@app.route('/')
def index():
    return render_template('landing.html')
@app.route('/map')
def map_view():
    return render_template('index.html', ors_api_key=ORS_API_KEY)
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated: return redirect(url_for('map_view'))
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user is None or not user.check_password(form.password.data):
            flash('Invalid username or password')
            return redirect(url_for('login'))
        login_user(user)
        return redirect(url_for('map_view'))
    return render_template('login.html', title='Sign In', form=form)
@app.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated: return redirect(url_for('map_view'))
    form = RegistrationForm()
    if form.validate_on_submit():
        user = User(username=form.username.data, email=form.email.data)
        user.set_password(form.password.data)
        db.session.add(user)
        db.session.commit()
        flash('Congratulations, you are now a registered user!')
        return redirect(url_for('login'))
    return render_template('register.html', title='Register', form=form)
@app.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('index'))
@app.route('/dashboard')
@login_required
def dashboard():
    stats = current_user.stats.order_by(UserStat.id.desc()).all()
    total_distance_km = sum(s.distance_m for s in stats) / 1000
    total_routes = len(stats)
    total_co2_emissions_kg = sum(s.co2_emissions_grams for s in stats) / 1000
    avg_greenness = sum(s.greenness_percent for s in stats) / total_routes if total_routes > 0 else 0
    badges = []
    if total_routes >= 1: badges.append({'name': 'First Trail', 'icon': '🗺️'})
    if any(s.travel_mode == 'foot-walking' for s in stats): badges.append({'name': 'Eco-Walker', 'icon': '🚶'})
    if any(s.travel_mode == 'cycling-regular' for s in stats): badges.append({'name': 'Green Cyclist', 'icon': '🚲'})
    if total_distance_km >= 42.2: badges.append({'name': 'Marathoner', 'icon': '🏃'})
    if total_co2_emissions_kg == 0 and total_routes > 0: badges.append({'name': 'Zero Carbon', 'icon': '💨'})
  
    all_badges = [
        {'id': 'first_trail', 'name': 'First Trail', 'icon': '🗺️', 'description': 'Save your first eco-friendly route.'},
        {'id': 'eco_walker', 'name': 'Eco-Walker', 'icon': '🚶', 'description': 'Complete a journey on foot.'},
        {'id': 'green_cyclist', 'name': 'Green Cyclist', 'icon': '🚲', 'description': 'Complete a journey by bike.'},
        {'id': 'marathoner', 'name': 'Marathoner', 'icon': '🏃', 'description': 'Travel more than 42.2 km in total.'},
        {'id': 'zero_carbon', 'name': 'Zero Carbon', 'icon': '💨', 'description': 'Complete a trip with zero CO₂ emissions.'},
        {'id': 'park_explorer', 'name': 'Park Explorer', 'icon': '🏞️', 'description': 'Choose a route with over 50% greenness.'},
        {'id': 'clean_air_champion', 'name': 'Air Champion', 'icon': '🌬️', 'description': 'Choose a route with an average AQI below 50.'},
        {'id': 'city_explorer', 'name': 'City Explorer', 'icon': '🏙️', 'description': 'Save 10 routes in total.'},
        {'id': 'green_veteran', 'name': 'Green Veteran', 'icon': '⭐', 'description': 'Save 50 routes in total.'},
        {'id': 'co2_crusader', 'name': 'CO₂ Crusader', 'icon': '🌳', 'description': 'Save over 1kg of CO₂ by choosing non-car routes.'},
        {'id': 'globetrotter', 'name': 'Globetrotter', 'icon': '🌍', 'description': 'Travel a total distance of over 1000 km.'},
        {'id': 'hat_trick', 'name': 'Hat-Trick', 'icon': '🎩', 'description': 'Save 3 routes in a single session.'},
        {'id': 'scenic_route', 'name': 'Scenic Route', 'icon': '🎨', 'description': 'Choose a route with over 75% greenness.'},
        {'id': 'fresh_air_fanatic', 'name': 'Fresh Air Fanatic', 'icon': '🫁', 'description': 'Choose 5 routes with an AQI below 50.'},
        {'id': 'leaderboard_hero', 'name': 'Leaderboard Hero', 'icon': '🏆', 'description': 'Make it to the top 10 on the leaderboard.'}
    ]

    unlocked_badges = set()
    if total_routes >= 1: unlocked_badges.add('first_trail')
    if any(s.travel_mode == 'foot-walking' for s in stats): unlocked_badges.add('eco_walker')
    if any(s.travel_mode == 'cycling-regular' for s in stats): unlocked_badges.add('green_cyclist')
    if total_distance_km >= 42.2: unlocked_badges.add('marathoner')
    if total_distance_km >= 1000: unlocked_badges.add('globetrotter')
    if any(s.co2_emissions_grams == 0 for s in stats): unlocked_badges.add('zero_carbon')
    if any(s.greenness_percent > 50 for s in stats): unlocked_badges.add('park_explorer')
    if any(s.greenness_percent > 75 for s in stats): unlocked_badges.add('scenic_route')
    if any(s.pollution_score < 50 for s in stats): unlocked_badges.add('clean_air_champion')
    if len([s for s in stats if s.pollution_score < 50]) >= 5: unlocked_badges.add('fresh_air_fanatic')
    if total_routes >= 10: unlocked_badges.add('city_explorer')
    if total_routes >= 50: unlocked_badges.add('green_veteran')
    
    total_co2_saved_kg = sum((s.distance_m / 1000) * 120 for s in stats if s.travel_mode != 'driving-car') / 1000
    if total_co2_saved_kg >= 1: unlocked_badges.add('co2_crusader')

   
    for badge in all_badges:
        badge['unlocked'] = badge['id'] in unlocked_badges
    return render_template('dashboard.html', title='Dashboard',
                           stats=stats,
                           total_distance=total_distance_km,
                           total_routes=total_routes,
                           total_co2_emissions=total_co2_emissions_kg,
                           avg_greenness=avg_greenness,
                           badges=all_badges)

@app.route('/leaderboard')
def leaderboard():
    top_users = db.session.query(
        User.username,
        db.func.sum(UserStat.co2_emissions_grams).label('total_co2')
    ).join(UserStat).group_by(User.id).order_by(db.asc('total_co2')).limit(10).all()
    return render_template('leaderboard.html', title='Leaderboard', users=top_users)

# --- API Routes ---
@app.route('/api/route', methods=['POST'])
def api_route():
    data = request.get_json()
    profile = data.get('profile', 'driving-car')
    stations = fetch_aqicn_stations()
    if not stations: return jsonify({"error": "Could not retrieve air quality data"}), 503
    
    ors_routes = get_routes_from_ors(data['start'], data['end'], profile)
    if not ors_routes or not ors_routes.get('bbox'): return jsonify({"error": "Could not find a route"}), 503

    BBOX_PADDING = 0.005
    bbox = ors_routes['bbox']
    padded_bbox_str = f"{bbox[1] - BBOX_PADDING},{bbox[0] - BBOX_PADDING},{bbox[3] + BBOX_PADDING},{bbox[2] + BBOX_PADDING}"
    
    overpass_query = f"""[out:json];(way["leisure"="park"]({padded_bbox_str});way["landuse"="forest"]({padded_bbox_str}););out geom;"""
    eco_zones = {}
    try:
        response = requests.post("https://overpass-api.de/api/interpreter", data=overpass_query, timeout=20)
        if response.ok: eco_zones = osm_to_geojson(response.json())
    except requests.RequestException:
        app.logger.warning("Could not fetch eco_zones for Green Score calculation.")

    ranked = rank_routes(ors_routes, stations, eco_zones, profile)
    if not ranked: return jsonify({"error": "Could not score routes"}), 500
    
    return jsonify({"routes": ranked})
@app.route('/api/ecozones', methods=['POST'])
@cache.memoize(timeout=3600)
def api_ecozones():
    bounds = request.get_json().get('bounds')
    if not bounds: return jsonify({"error": "Missing map bounds"}), 400
    b = bounds
    bbox_str = f"{b['_southWest']['lat']},{b['_southWest']['lng']},{b['_northEast']['lat']},{b['_northEast']['lng']}"
    overpass_query = f"""[out:json][timeout:35];(way["leisure"="park"]({bbox_str});way["landuse"="forest"]({bbox_str});way["natural"="wood"]({bbox_str}););out geom;"""
    try:
        response = requests.post("https://overpass-api.de/api/interpreter", data=overpass_query, timeout=40)
        response.raise_for_status()
        return jsonify(osm_to_geojson(response.json()))
    except requests.RequestException as e:
        app.logger.error(f"Overpass API error: {e}")
        return jsonify({"error": "Failed to fetch eco-zone data"}), 503
@app.route('/api/stations')
@cache.cached(timeout=3600)
def api_stations():
    stations = fetch_aqicn_stations()
    if stations is None: return jsonify([])
    return jsonify(stations)
@app.route('/api/save_stat', methods=['POST'])
@login_required
def save_stat():
    data = request.get_json()
    if not data: return jsonify({'status': 'error', 'message': 'No data provided'}), 400
    stat = UserStat(
        distance_m=data.get('distance_m'),
        greenness_percent=data.get('greenness_percent'),
        pollution_score=data.get('pollution_score'),
        co2_emissions_grams=data.get('co2_emissions_grams'),
        travel_mode=data.get('travel_mode'),
        user_id=current_user.id
    )
    db.session.add(stat)
    db.session.commit()
    return jsonify({'status': 'success'})
@app.route('/api/weather', methods=['POST'])
def api_weather():
    if not TOMORROW_API_KEY:
        return jsonify({"error": "Weather API key not configured."}), 500
    
    data = request.get_json()
    lat = data.get('lat')
    lon = data.get('lon')

    if not lat or not lon:
        return jsonify({"error": "Latitude and longitude are required."}), 400

    url = "https://api.tomorrow.io/v4/weather/realtime"
    params = { "location": f"{lat},{lon}", "apikey": TOMORROW_API_KEY, "units": "metric" }
    
    try:
        response = requests.get(url, params=params)
        response.raise_for_status()
        weather_data = response.json()['data']['values']
        
        result = {
            "temperature": weather_data.get('temperature'),
            "windSpeed": weather_data.get('windSpeed'),
            "weatherCode": weather_data.get('weatherCode'),
            "precipitationType": weather_data.get('precipitationType'),
            "precipitationIntensity": weather_data.get('precipitationIntensity', 0)
        }
        return jsonify(result)
        
    except requests.RequestException as e:
        app.logger.error(f"Tomorrow.io API error: {e}")
        return jsonify({"error": "Failed to fetch weather data."}), 503
    except KeyError:
        app.logger.error("Unexpected response structure from Tomorrow.io API.")
        return jsonify({"error": "Failed to parse weather data."}), 500

# --- Database CLI Command ---
@app.cli.command("init-db")
def init_db_command():
    """Creates the database tables."""
    db.create_all()
    click.echo("Initialized the database.")