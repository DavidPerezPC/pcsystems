"""Validación de tipos del payload. Secciones 6 y 5.5 de CLAUDE.md."""

from decimal import Decimal

from odoo.tests import TransactionCase, tagged

from ..services.errors import ApiError
from ..services.schemas import (
    to_date,
    to_decimal,
    validate_lot,
)


@tagged("post_install", "-at_install", "ferommis_api")
class TestSchemas(TransactionCase):

    def test_decimal_desde_cadena(self):
        self.assertEqual(to_decimal("4284.00", "total"), Decimal("4284.00"))

    def test_decimal_rechaza_float(self):
        """Un float ya perdió precisión: se rechaza en la frontera, no después."""
        with self.assertRaises(ApiError) as caught:
            to_decimal(4284.00, "total")
        self.assertEqual(caught.exception.code, "VAL_004")

    def test_decimal_opcional_vale_cero(self):
        self.assertEqual(to_decimal(None, "ret_iva", required=False), Decimal("0.00"))

    def test_decimal_requerido_ausente(self):
        with self.assertRaises(ApiError) as caught:
            to_decimal(None, "total")
        self.assertEqual(caught.exception.code, "VAL_003")

    def test_fecha_invalida(self):
        with self.assertRaises(ApiError) as caught:
            to_date("05/11/2026", "fecha")
        self.assertEqual(caught.exception.code, "VAL_004")

    def _lote(self, **overrides):
        payload = {
            "external_id": "FERO-LOTE-512",
            "colaborador_id": 84,
            "colaborador_codigo": "COL-0084",
            "journal_id": 12,
            "journal_code": "BAJIO",
            "fecha": "2026-11-15",
            "periodo_inicio": "2026-11-09",
            "periodo_fin": "2026-11-15",
            "descripcion": "REEMBOLSO PRUEBA",
            "importe": "22265.35",
            "moneda": "MXN",
        }
        payload.update(overrides)
        return payload

    def _codigo(self, payload):
        with self.assertRaises(ApiError) as caught:
            validate_lot(payload)
        return caught.exception.code

    def test_lote_valido(self):
        data = validate_lot(self._lote())
        self.assertEqual(data["external_id"], "FERO-LOTE-512")
        self.assertEqual(data["importe"], Decimal("22265.35"))
        self.assertEqual(data["fecha"].isoformat(), "2026-11-15")
        self.assertEqual((data["journal_id"], data["journal_code"]), (12, "BAJIO"))
        self.assertEqual((data["colaborador_id"], data["colaborador_codigo"]), (84, "COL-0084"))

    def test_lote_sin_campos_requeridos(self):
        for key in ("external_id", "colaborador_id", "colaborador_codigo", "journal_id", "journal_code", "fecha",
                    "importe"):
            payload = self._lote()
            del payload[key]
            self.assertEqual(self._codigo(payload), "VAL_003", key)

    def test_lote_importe_invalido(self):
        self.assertEqual(self._codigo(self._lote(importe="0.00")), "VAL_004")
        self.assertEqual(self._codigo(self._lote(importe="-5.00")), "VAL_004")
        self.assertEqual(self._codigo(self._lote(importe="10.001")), "VAL_004")
        self.assertEqual(self._codigo(self._lote(importe=100.5)), "VAL_004")

    def test_lote_moneda_distinta(self):
        self.assertEqual(self._codigo(self._lote(moneda="USD")), "VAL_004")

    def test_lote_periodo_invertido(self):
        payload = self._lote(periodo_inicio="2026-11-15", periodo_fin="2026-11-09")
        self.assertEqual(self._codigo(payload), "VAL_004")

    def test_lote_id_de_diario_invalido(self):
        for bad in ("12", 12.0, True, -1, 0):
            self.assertEqual(self._codigo(self._lote(journal_id=bad)), "VAL_004", bad)
