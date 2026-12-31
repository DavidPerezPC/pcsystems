"""Criterios de aceptación 1 a 4 de la sección 11 de CLAUDE.md."""

import time

from odoo.tests import tagged

from .common import FerommisApiCase


@tagged("post_install", "-at_install", "ferommis_api")
class TestAuth(FerommisApiCase):

    def test_01_sin_api_key(self):
        """Criterio 1: petición sin X-API-Key devuelve 401 AUTH_001."""
        url = self.base_url() + "/api/v1/ferommis/salud"
        response = self.opener.get(url, headers={"Content-Type": "application/json"})
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "AUTH_001")

    def test_02_api_key_desconocida(self):
        """Una API key que no existe también es AUTH_001, no AUTH_003."""
        status, body = self._call("/salud", api_key="no-existe-esta-key")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "AUTH_001")

    def test_03_firma_invalida(self):
        """Criterio 2: firma con un secreto distinto devuelve 401 AUTH_003."""
        status, body = self._call("/salud", secret="otro-secreto-cualquiera")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "AUTH_003")

    def test_04_timestamp_vencido(self):
        """Criterio 3: un timestamp de hace diez minutos devuelve 401 AUTH_004."""
        status, body = self._call("/salud", timestamp=int(time.time()) - 600)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "AUTH_004")

    def test_05_timestamp_ausente(self):
        """Sin X-Timestamp no se puede validar la firma: AUTH_004."""
        url = self.base_url() + "/api/v1/ferommis/salud"
        response = self.opener.get(
            url, headers={"X-API-Key": self.api_key, "X-Signature": "00"}
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "AUTH_004")

    def test_06_cliente_inactivo(self):
        """Un cliente archivado devuelve AUTH_002."""
        self.client.active = False
        status, body = self._call("/salud")
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "AUTH_002")

    def test_07_ip_no_autorizada(self):
        """Con lista blanca configurada, otra IP devuelve 403 AUTH_005."""
        self.client.allowed_ips = "10.99.99.99"
        status, body = self._call("/salud")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "AUTH_005")

    def test_08_salud_ok(self):
        """Petición bien firmada: 200 con la envoltura del contrato."""
        status, body = self._call("/salud")
        self.assertEqual(status, 200)
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["modulo"], "ferommis_gastos_api")
        self.assertEqual(body["data"]["cliente"], "DataPixel")
        self.assertIsNone(body["error"])
        self.assertTrue(body["request_id"])

    def test_09_rate_limit(self):
        """Rate limit (sección 8.1): superar el límite por minuto devuelve 429 RATE_001."""
        self.client.rate_limit_per_min = 3
        for _index in range(3):
            status, _body = self._call("/salud")
            self.assertEqual(status, 200)
        status, body = self._call("/salud")
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "RATE_001")

    def test_10_bitacora_registra(self):
        """Toda petición deja rastro en la bitácora, con su código de estado."""
        before = self.env["ferommis.api.log"].search_count([])
        self._call("/salud")
        after = self.env["ferommis.api.log"].search_count([])
        self.assertGreater(after, before)

    def test_11_firma_cubre_el_cuerpo(self):
        """Alterar el cuerpo después de firmar invalida la firma."""
        body_bytes = b'{"external_id": "FERO-LOTE-1"}'
        headers = self._headers(body_bytes)
        url = self.base_url() + "/api/v1/ferommis/lotes"
        response = self.opener.post(
            url, data=b'{"external_id": "FERO-LOTE-2"}', headers=headers
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["error"]["code"], "AUTH_003")
