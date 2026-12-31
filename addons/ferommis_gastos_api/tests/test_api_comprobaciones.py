"""`POST /lotes/{lote}/comprobaciones` de punta a punta. Criterios 4, 5, 18 y 23."""

import json
from unittest.mock import patch

from odoo.tests import tagged
from odoo.tools import mute_logger

from ..services.reconciler import Reconciler
from .common import FerommisApiCase, lot_payload, setup_lot_fixtures, setup_voucher_fixtures, \
    voucher_payload

PATH = "/lotes/FERO-LOTE-T512/comprobaciones"


@tagged("post_install", "-at_install", "ferommis_api")
class TestApiComprobaciones(FerommisApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)
        setup_voucher_fixtures(cls)

    def setUp(self):
        super().setUp()
        status, body = self._call("/lotes", lot_payload(self.journal), method="POST")
        self.assertEqual(status, 201, body)
        self.batch = self.env["ferommis.gastos.batch"].browse(body["data"]["batch_id"])

    def _moves(self):
        return self.env["account.move"].search(
            [("ferommis_external_ref", "=", "FERO-GASTO-T1042")]
        )

    def test_04_misma_clave_de_idempotencia(self):
        status, body = self._call(PATH, voucher_payload(self), method="POST",
                                  idempotency_key="clave-fija-1")
        self.assertEqual(status, 201, body)
        body_bytes = json.dumps(voucher_payload(self)).encode()
        response = self.opener.request(
            "POST", self.base_url() + "/api/v1/ferommis" + PATH, data=body_bytes,
            headers=self._headers(body_bytes, idempotency_key="clave-fija-1"),
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers.get("X-Idempotent-Replay"), "true")
        self.assertEqual(response.json()["data"]["move_id"], body["data"]["move_id"])
        self.assertEqual(len(self._moves()), 1)

    def test_05_otra_clave_misma_comprobacion(self):
        status, first = self._call(PATH, voucher_payload(self), method="POST")
        self.assertEqual(status, 201, first)
        status, again = self._call(PATH, voucher_payload(self), method="POST")
        self.assertEqual(status, 200, again)
        self.assertEqual(again["data"]["move_id"], first["data"]["move_id"])
        self.assertEqual(len(self._moves()), 1)

    def test_18_fallo_al_conciliar_no_deja_nada(self):
        def boom(self_, move):
            raise RuntimeError("fallo simulado al conciliar")

        with patch.object(Reconciler, "apply_invoice", boom), \
                mute_logger("odoo.addons.ferommis_gastos_api.controllers.auth"):
            status, body = self._call(PATH, voucher_payload(self), method="POST")
        self.assertEqual(status, 500, body)
        self.assertEqual(body["error"]["code"], "SRV_001")
        self.assertFalse(self._moves())
        self.assertFalse(self.env["ir.attachment"].search(
            [("name", "in", ("SOCVS-T1.xml", "SOCVS-T1.pdf"))]))
        self.assertFalse(self.env["account.move"].search(
            [("ferommis_cfdi_uuid", "=", "A0A0A0A0-1111-4222-8333-000000000001")]))
        self.assertEqual(self.batch.amount_pending, 22265.35)

    def test_23_bitacora_sin_base64(self):
        payload = voucher_payload(self)
        status, body = self._call(PATH, payload, method="POST")
        self.assertEqual(status, 201, body)
        log = self.env["ferommis.api.log"].sudo().search(
            [("request_id", "=", body["request_id"])], limit=1
        )
        content = payload["comprobantes"][0]["contenido_base64"]
        self.assertNotIn(content, log.request_body)
        self.assertIn("omitido", log.request_body)

    def test_error_de_validacion_por_http(self):
        status, body = self._call(PATH, voucher_payload(self, lineas=[]), method="POST")
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "VAL_003")
