"""Tests for the SwarmGatewayClient."""

import pytest
import requests_mock
from requests.exceptions import RequestException

from swarm_provenance_mcp.gateway_client import SwarmGatewayClient


class TestSwarmGatewayClient:
    """Test cases for SwarmGatewayClient."""

    def setup_method(self):
        """Set up test fixtures."""
        self.base_url = "http://test-gateway:8001"
        self.client = SwarmGatewayClient(base_url=self.base_url)

    def teardown_method(self):
        """Clean up after tests."""
        self.client.close()

    def test_purchase_stamp_success(self):
        """Test successful stamp purchase."""
        with requests_mock.Mocker() as m:
            expected_response = {
                "batchID": "test-batch-id-123",
                "message": "Postage stamp purchased successfully",
            }
            m.post(f"{self.base_url}/api/v1/stamps/", json=expected_response)

            result = self.client.purchase_stamp(
                duration_hours=25, size="small", label="test-stamp"
            )

            assert result == expected_response
            assert m.last_request.json() == {
                "duration_hours": 25,
                "size": "small",
                "label": "test-stamp",
            }

    def test_purchase_stamp_without_label(self):
        """Test stamp purchase without label."""
        with requests_mock.Mocker() as m:
            expected_response = {
                "batchID": "test-batch-id-456",
                "message": "Postage stamp purchased successfully",
            }
            m.post(f"{self.base_url}/api/v1/stamps/", json=expected_response)

            result = self.client.purchase_stamp(duration_hours=48)

            assert result == expected_response
            assert m.last_request.json() == {"duration_hours": 48, "size": "small"}

    def test_get_stamp_details_success(self):
        """Test successful stamp details retrieval."""
        stamp_id = "test-stamp-id"
        with requests_mock.Mocker() as m:
            expected_response = {
                "batchID": stamp_id,
                "amount": "2000000000",
                "depth": 17,
                "expectedExpiration": "2024-12-31-23-59",
                "usable": True,
                "utilization": 25.5,
            }
            m.get(f"{self.base_url}/api/v1/stamps/{stamp_id}", json=expected_response)

            result = self.client.get_stamp_details(stamp_id)

            assert result == expected_response

    def test_list_stamps_success(self):
        """Test successful stamp listing."""
        with requests_mock.Mocker() as m:
            expected_response = {
                "stamps": [
                    {"batchID": "stamp-1", "amount": "2000000000", "depth": 17},
                    {"batchID": "stamp-2", "amount": "500000000", "depth": 16},
                ],
                "total_count": 2,
            }
            m.get(f"{self.base_url}/api/v1/stamps/", json=expected_response)

            result = self.client.list_stamps()

            assert result == expected_response

    def test_extend_stamp_success(self):
        """Test successful stamp extension."""
        stamp_id = "test-stamp-id"
        with requests_mock.Mocker() as m:
            expected_response = {
                "batchID": stamp_id,
                "message": "Postage stamp extended successfully",
            }
            m.patch(
                f"{self.base_url}/api/v1/stamps/{stamp_id}/extend",
                json=expected_response,
            )

            result = self.client.extend_stamp(stamp_id, 48)

            assert result == expected_response
            assert m.last_request.json() == {"duration_hours": 48}

    def test_check_stamp_health_success(self):
        """Test successful stamp health check."""
        stamp_id = "test-stamp-id"
        with requests_mock.Mocker() as m:
            expected_response = {
                "stamp_id": stamp_id,
                "can_upload": True,
                "errors": [],
                "warnings": [],
                "status": {"exists": True, "usable": True, "utilizationPercent": 10.0},
            }
            m.get(
                f"{self.base_url}/api/v1/stamps/{stamp_id}/check",
                json=expected_response,
            )

            result = self.client.check_stamp_health(stamp_id)

            assert result == expected_response
            assert result["can_upload"] is True

    def test_get_wallet_info_success(self):
        """Test successful wallet info retrieval."""
        with requests_mock.Mocker() as m:
            expected_response = {
                "walletAddress": "0x1234567890abcdef1234567890abcdef12345678",
                "bzzBalance": "5000000000000000",
            }
            m.get(f"{self.base_url}/api/v1/wallet", json=expected_response)

            result = self.client.get_wallet_info()

            assert result == expected_response

    def test_get_notary_info_success(self):
        """Test successful notary info retrieval."""
        with requests_mock.Mocker() as m:
            expected_response = {
                "enabled": True,
                "available": True,
                "address": "0xabcdef",
                "message": "Notary is operational",
            }
            m.get(f"{self.base_url}/api/v1/notary/info", json=expected_response)

            result = self.client.get_notary_info()

            assert result == expected_response
            assert result["enabled"] is True

    def test_request_failure(self):
        """Test handling of request failures."""
        with requests_mock.Mocker() as m:
            m.get(f"{self.base_url}/api/v1/stamps/", status_code=500)

            with pytest.raises(RequestException):
                self.client.list_stamps()

    def test_custom_headers(self):
        """Test that custom headers are set correctly."""
        with requests_mock.Mocker() as m:
            m.get(
                f"{self.base_url}/api/v1/stamps/", json={"stamps": [], "total_count": 0}
            )

            self.client.list_stamps()

            request_headers = m.last_request.headers
            assert "Content-Type" in request_headers
            assert request_headers["Content-Type"] == "application/json"
            assert "User-Agent" in request_headers
            assert "swarm-provenance-mcp" in request_headers["User-Agent"]
            assert "X-Payment-Mode" in request_headers
            assert request_headers["X-Payment-Mode"] == "free"

    def test_upload_data_unsigned(self):
        """Test that unsigned upload sends no sign query param."""
        with requests_mock.Mocker() as m:
            stamp_id = "a" * 64
            expected_response = {"reference": "b" * 64}
            m.post(f"{self.base_url}/api/v1/data/", json=expected_response)

            result = self.client.upload_data('{"key": "value"}', stamp_id)

            assert result["reference"] == "b" * 64
            assert "sign" not in m.last_request.qs

    def test_upload_data_with_notary_sign(self):
        """Test that notary sign upload includes ?sign=notary query param."""
        with requests_mock.Mocker() as m:
            stamp_id = "a" * 64
            # The gateway's answer to a signed upload has no signature fields.
            expected_response = {
                "reference": "c" * 64,
                "message": "Data uploaded successfully",
                "expires_at": None,
                "timing": None,
            }
            m.post(f"{self.base_url}/api/v1/data/", json=expected_response)

            result = self.client.upload_data('{"key": "value"}', stamp_id, sign="notary")

            assert result["reference"] == "c" * 64
            assert m.last_request.qs.get("sign") == ["notary"]
