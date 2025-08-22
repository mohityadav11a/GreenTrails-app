# tests/test_app.py

import pytest
from app import app as flask_app

@pytest.fixture
def app():
    yield flask_app

@pytest.fixture
def client(app):
    return app.test_client()

def test_api_route_endpoint(client):
    """
    Test the /api/route endpoint with a sample request.
    NOTE: This is an integration test and will make REAL API calls.
    """
    # A short route in Gurugram
    payload = {
        "start": {"lat": 28.4595, "lon": 77.0266},
        "end": {"lat": 28.4700, "lon": 77.0400}
    }

    response = client.post('/api/route', json=payload)

    # Assert that the request was successful
    assert response.status_code == 200

    # Assert that the response is valid JSON
    json_data = response.get_json()
    assert json_data is not None

    # Assert that the response has the expected structure
    assert 'routes' in json_data
    assert isinstance(json_data['routes'], list)
    assert len(json_data['routes']) > 0
    assert 'name' in json_data['routes']
    assert 'geometry' in json_data['routes']