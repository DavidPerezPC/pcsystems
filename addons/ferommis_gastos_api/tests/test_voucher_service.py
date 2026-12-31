"""Comprobación con CFDI. Criterios 10–17, 20–22, 25 y 40–42 de CLAUDE.md (sección 11)."""

import copy

from odoo.tests import TransactionCase, tagged

from ..services.errors import ApiError
from ..services.lot_service import LotService
from ..services.voucher_service import VoucherService
from .common import (
    SUPPLIER_RFC, attachment, cfdi_xml, deposit_payload, lot_payload, non_deductible_payload,
    setup_lot_fixtures, setup_voucher_fixtures, voucher_payload,
)

LOT = "FERO-LOTE-T512"


@tagged("post_install", "-at_install", "ferommis_api")
class TestVoucherService(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)
        setup_voucher_fixtures(cls)
        user = cls.env["res.users"].create(
            {
                "name": "DataPixel (técnico) comprobaciones",
                "login": "datapixel.comprobaciones.test",
                "group_ids": [
                    (4, cls.env.ref("ferommis_gastos_api.group_integracion").id),
                    (4, cls.env.ref("base.group_user").id),
                ],
            }
        )
        cls.client = cls.env["ferommis.api.client"].create(
            {"name": "DataPixel comprobaciones", "user_id": user.id,
             "company_id": cls.env.company.id}
        )
        cls.service_env = cls.env(user=user)

    def setUp(self):
        super().setUp()
        self.batch = self._open_lot()

    # ------------------------------------------------------------------
    def _open_lot(self, **overrides):
        data, _w, _s = LotService(self.service_env, self.client.sudo()).open(
            lot_payload(self.journal, **overrides)
        )
        return self.env["ferommis.gastos.batch"].browse(data["batch_id"])

    def _add(self, payload=None, lot=LOT, **overrides):
        payload = payload or voucher_payload(self, **overrides)
        service = VoucherService(self.service_env, self.client.sudo())
        return service.add(lot, payload)

    def _error(self, payload=None, lot=LOT, **overrides):
        with self.assertRaises(ApiError) as caught:
            self._add(payload, lot=lot, **overrides)
        return caught.exception

    def _codes(self, warnings):
        return [w["code"] for w in warnings]

    def _payload(self, **overrides):
        return voucher_payload(self, **overrides)

    def _line(self, payload, index=0):
        return payload["lineas"][index]

    # ------------------------------------------------------------------
    def test_10_factura_conciliada_contra_el_lote(self):
        data, warnings, status = self._add()
        self.assertEqual(status, 201)
        move = self.env["account.move"].browse(data["move_id"])
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.move_type, "in_invoice")
        self.assertEqual(move.partner_id.vat, SUPPLIER_RFC)
        self.assertEqual(move.amount_total, 1160.0)
        self.assertEqual(move.ferommis_batch_id, self.batch)
        self.assertIn(move.payment_state, ("paid", "in_payment"))

        line = move.invoice_line_ids
        self.assertEqual(line.account_id, self.expense_account)
        self.assertEqual(line.tax_ids, self.iva16)
        # Criterio 11: sin analítica en la comprobación, la del colaborador al 100 %.
        self.assertEqual(line.analytic_distribution, {str(self.analytic.id): 100.0})

        # Pendiente y línea del lote.
        self.assertEqual(data["lote"]["pendiente"], "21105.35")
        self.assertEqual(self.batch.amount_pending, 21105.35)
        st_line = self.batch.statement_line_id
        self.assertEqual(st_line.partner_id, self.partner)
        self.assertFalse(st_line.is_reconciled)
        _liquidity, suspense, other = st_line._seek_for_lines()
        self.assertEqual(suspense.partner_id, self.partner, "el resto es del colaborador")
        self.assertAlmostEqual(sum(suspense.mapped("balance")), 21105.35)
        self.assertEqual(other.reconciled_lines_ids.move_id, move)

        # Comprobantes y CFDI recibido (criterio 42).
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(sorted(attachments.mapped("name")), ["SOCVS-T1.pdf", "SOCVS-T1.xml"])
        self.assertEqual(move.l10n_mx_edi_cfdi_uuid, "A0A0A0A0-1111-4222-8333-000000000001")
        self.assertEqual(move.l10n_mx_edi_payment_method_id.code, "28")

        # Criterio 41: datos adicionales en el segundo renglón de la etiqueta.
        self.assertEqual(
            line.name,
            "SERVICIOS DE CAFETERÍA AL 16%\nMotivo alimento: Otros · Fecha real: 09/11/2026",
        )
        self.assertNotIn("WRN_080", self._codes(warnings))

    def test_10_analitica_enviada(self):
        plan = self.env["account.analytic.plan"].create({"name": "Plan DP 2"})
        other = self.env["account.analytic.account"].create(
            {"name": "Otra analítica", "code": "T99002", "plan_id": plan.id}
        )
        data, _w, _s = self._add(analitica_id=other.id, analitica_codigo="T99002")
        move = self.env["account.move"].browse(data["move_id"])
        self.assertEqual(move.invoice_line_ids.analytic_distribution, {str(other.id): 100.0})

    def test_11_analitica_con_clave_equivocada(self):
        error = self._error(analitica_id=self.analytic.id, analitica_codigo="020301")
        self.assertEqual(error.code, "VAL_022")
        self.assertEqual(error.details[0]["codigo_odoo"], "T99001")

    def test_12_ish_como_linea_sin_impuestos(self):
        payload = self._payload()
        payload["totales"].update({"imp_hospedaje": "35.00", "total": "1195.00"})
        payload["lineas"].append({
            "orden": 2, "tipo": "impuesto_local", "descripcion": "ISH",
            "producto_id": self.p_ish.product_variant_id.id, "producto_codigo": "T-ISH",
            "cuenta_id": self.ish_account.id, "cuenta_codigo": self.ish_account.code,
            "cantidad": "1.000", "precio": "35.000000", "importe": "35.00", "impuestos": [],
        })
        payload["comprobantes"][0] = attachment(cfdi_xml(total="1195.00"), "xml", "SOCVS-T1.xml")
        data, _w, _s = self._add(payload)
        move = self.env["account.move"].browse(data["move_id"])
        ish = move.invoice_line_ids.filtered(lambda l: l.product_id == self.p_ish.product_variant_id)
        self.assertEqual(ish.account_id, self.ish_account)
        self.assertFalse(ish.tax_ids)
        self.assertEqual(ish.name, "ISH", "los datos adicionales no van en el ISH")
        self.assertEqual(move.amount_total, 1195.0)

    def test_12_sin_lineas(self):
        self.assertEqual(self._error(lineas=[]).code, "VAL_003")

    def test_13_propina_sin_cuenta_y_retencion(self):
        payload = self._payload(propina={"importe": "50.00"})
        if self.ret_isr:
            payload["totales"].update({"ret_isr": "100.00", "total": "1060.00"})
            self._line(payload)["impuestos"].append(
                {"clave": "RET_ISR", "tasa": "0.100000", "base": "1000.00", "importe": "100.00"}
            )
        data, _w, _s = self._add(payload)
        move = self.env["account.move"].browse(data["move_id"])
        tip = move.invoice_line_ids.filtered(lambda l: l.name == "Propina")
        self.assertEqual(tip.account_id, self.non_deductible)
        expected = 1110.0 if self.ret_isr else 1210.0
        self.assertEqual(move.amount_total, expected)
        self.assertEqual(data["importe"], "%.2f" % expected)

    def test_14_tolerancia(self):
        payload = self._payload()
        payload["totales"]["total"] = "1160.01"
        payload["totales"]["iva"] = "160.01"
        self._line(payload)["impuestos"][0]["importe"] = "160.01"
        data, warnings, _s = self._add(payload)
        self.assertIn("WRN_010", self._codes(warnings))
        self.assertEqual(self.env["account.move"].browse(data["move_id"]).amount_total, 1160.01)

    def test_v5_iva_como_el_cfdi(self):
        """Caso real CAFE SIRENA: 114.66 × 16 % = 18.3456; el CFDI dice 18.34, Odoo 18.35."""
        payload = self._payload()
        payload["totales"].update({"subtotal": "114.66", "iva": "18.34", "total": "133.00"})
        self._line(payload).update({"precio": "114.660000", "importe": "114.66"})
        self._line(payload)["impuestos"][0].update({"base": "114.66", "importe": "18.34"})
        payload["comprobantes"][0] = attachment(cfdi_xml(total="133.00"), "xml", "SOCVS-T1.xml")
        data, warnings, _s = self._add(payload)
        move = self.env["account.move"].browse(data["move_id"])
        self.assertEqual(move.amount_total, 133.0)
        self.assertEqual(move.amount_tax, 18.34)
        tax_line = move.line_ids.filtered(lambda l: l.display_type == "tax")
        self.assertEqual(tax_line.debit, 18.34)
        self.assertEqual(data["lote"]["pendiente"], "22132.35")
        self.assertIn("WRN_010", self._codes(warnings))
        self.assertIn(move.payment_state, ("paid", "in_payment"))

    def test_gasolina_base_gravada_y_no_objeto(self):
        """Factura ARCO BI-68081: un concepto de 726.99 que DataPixel parte en base gravada
        (IVA del XML) y parte no objeto (IEPS incluido en el precio), las dos con el mismo
        producto y cuenta; la primera con vehículo de la flotilla."""
        payload = self._payload()
        payload["totales"].update({"subtotal": "726.99", "iva": "113.01", "total": "840.00"})
        line = self._line(payload)
        line.update({"descripcion": "ARCO REGULAR minimo 87 octanos", "cantidad": "1",
                     "precio": "706.29", "importe": "706.29",
                     "vehiculo_id": self.vehicle.id, "vehiculo_codigo": self.vehicle.name})
        line["impuestos"] = [{"clave": "IVA16", "tasa": "0.160000", "base": "706.29",
                              "importe": "113.01"}]
        payload["lineas"].append(dict(
            line, orden=2, descripcion="Parte no objeto de IVA", precio="20.70",
            importe="20.70", vehiculo_id=None, vehiculo_codigo=None,
            impuestos=[{"clave": "NO_OBJETO", "tasa": "0", "importe": "0.00"}],
        ))
        payload["comprobantes"][0] = attachment(cfdi_xml(total="840.00"), "xml", "BI68081.xml")
        data, warnings, _s = self._add(payload)
        move = self.env["account.move"].browse(data["move_id"])
        self.assertEqual(move.amount_untaxed, 726.99)
        self.assertEqual(move.amount_tax, 113.01)
        self.assertEqual(move.amount_total, 840.0)
        gravada, no_objeto = move.invoice_line_ids.sorted("sequence")
        self.assertEqual(gravada.tax_ids, self.iva16)
        self.assertEqual(gravada.vehicle_id, self.vehicle)
        self.assertEqual(no_objeto.tax_ids, self.no_objeto)
        self.assertFalse(no_objeto.vehicle_id)
        self.assertEqual(no_objeto.account_id, gravada.account_id)
        # account_fleet registra el servicio del vehículo al contabilizar.
        self.assertTrue(gravada.vehicle_log_service_ids)
        self.assertNotIn("WRN_010", self._codes(warnings))

    def test_vehiculo_con_clave_equivocada(self):
        payload = self._payload()
        self._line(payload).update({"vehiculo_id": self.vehicle.id, "vehiculo_codigo": "OTRO"})
        error = self._error(payload)
        self.assertEqual(error.code, "VAL_022")
        self.assertEqual(error.details[0]["tipo"], "vehiculo")

    def test_14_diferencia_grande(self):
        payload = self._payload(external_id="FERO-GASTO-T1043")
        payload["totales"]["total"] = "1165.00"
        self.assertEqual(self._error(payload).code, "VAL_030")

    def test_15_uuid_repetido(self):
        self._add()
        payload = self._payload(external_id="FERO-GASTO-T2000", no_factura="OTRA")
        error = self._error(payload)
        self.assertEqual(error.code, "VAL_032")

    def test_15_uuid_capturado_a_mano(self):
        """Factura manual con XML (FACTU/2026/09/0397 en la copia) también cuenta."""
        manual = self.env["account.move"].search(
            [("l10n_mx_edi_cfdi_uuid", "!=", False), ("move_type", "=", "in_invoice"),
             ("company_id", "=", self.env.company.id)], limit=1,
        )
        if not manual:
            self.skipTest("La base no tiene facturas de proveedor con CFDI")
        uuid = manual.l10n_mx_edi_cfdi_uuid
        payload = self._payload(uuid_fiscal=uuid)
        payload["comprobantes"][0] = attachment(cfdi_xml(uuid_fiscal=uuid), "xml")
        self.assertEqual(self._error(payload).code, "VAL_032")

    def test_17_excede_el_pendiente(self):
        self._open_lot(external_id="FERO-LOTE-CHICO", importe="500.00")
        error = self._error(lot="FERO-LOTE-CHICO")
        self.assertEqual(error.code, "VAL_031")
        self.assertFalse(self.env["account.move"].search(
            [("ferommis_external_ref", "=", "FERO-GASTO-T1042")]))

    def test_20_pendiente_cero_concilia_el_lote(self):
        batch = self._open_lot(external_id="FERO-LOTE-JUSTO", importe="1160.00")
        data, _w, _s = self._add(lot="FERO-LOTE-JUSTO")
        self.assertEqual(data["lote"]["pendiente"], "0.00")
        self.assertEqual(batch.state, "conciliado")
        self.assertTrue(batch.statement_line_id.is_reconciled)

    def test_dos_comprobaciones_seguidas(self):
        self._add()
        payload = self._payload(external_id="FERO-GASTO-T1044", no_factura="SOCVS-T2",
                                uuid_fiscal="11111111-2222-3333-4444-555555555555")
        payload["comprobantes"][0] = attachment(
            cfdi_xml(uuid_fiscal="11111111-2222-3333-4444-555555555555"), "xml")
        data, _w, _s = self._add(payload)
        self.assertEqual(data["lote"]["pendiente"], "19945.35")
        self.assertEqual(len(self.batch.move_ids), 2)
        _l, suspense, other = self.batch.statement_line_id._seek_for_lines()
        self.assertEqual(len(other), 2)
        self.assertAlmostEqual(sum(suspense.mapped("balance")), 19945.35)

    def test_21_mas_de_tres_comprobantes(self):
        payload = self._payload()
        payload["comprobantes"] += [attachment(b"foto", "foto"), attachment(b"foto2", "foto")]
        self.assertEqual(self._error(payload).code, "VAL_042")

    def test_22_xml_de_otro_uuid(self):
        payload = self._payload()
        payload["comprobantes"][0] = attachment(
            cfdi_xml(uuid_fiscal="99999999-0000-0000-0000-000000000000"), "xml")
        self.assertEqual(self._error(payload).code, "VAL_041")

    def test_42_factura_sin_xml(self):
        payload = self._payload()
        payload["comprobantes"] = payload["comprobantes"][1:]
        error = self._error(payload)
        self.assertEqual((error.code, error.field), ("VAL_003", "comprobantes"))

    def test_25_reenvios(self):
        first, _w, _s = self._add()
        again, _w, status = self._add()
        self.assertEqual(status, 200)
        self.assertEqual(again["move_id"], first["move_id"])
        changed = self._payload(no_factura="CAMBIADA")
        self.assertEqual(self._error(changed).code, "BIZ_010")
        self._open_lot(external_id="FERO-LOTE-OTRO")
        self.assertEqual(self._error(lot="FERO-LOTE-OTRO").code, "BIZ_013")

    def test_lote_cerrado_o_inexistente(self):
        self.batch.state = "cerrado"
        self.assertEqual(self._error().code, "BIZ_012")
        self.assertEqual(self._error(lot="NO-EXISTE").code, "NOT_FOUND")

    def test_40_cuenta_distinta_del_producto(self):
        payload = self._payload()
        self._line(payload).update(
            {"cuenta_id": self.other_expense.id, "cuenta_codigo": self.other_expense.code})
        data, warnings, _s = self._add(payload)
        self.assertIn("WRN_080", self._codes(warnings))
        move = self.env["account.move"].browse(data["move_id"])
        self.assertEqual(move.invoice_line_ids.account_id, self.other_expense)

    def test_40_sin_cuenta(self):
        payload = self._payload()
        del self._line(payload)["cuenta_id"]
        del self._line(payload)["cuenta_codigo"]
        error = self._error(payload)
        self.assertEqual(error.code, "VAL_003")

    def test_41_datos_adicionales_invalidos(self):
        self.assertEqual(self._error(datos_adicionales={"a": {"b": 1}}).code, "VAL_004")
        self.assertEqual(self._error(datos_adicionales={"observacion": "x" * 600}).code,
                         "VAL_004")

    def test_producto_con_clave_que_no_corresponde(self):
        payload = self._payload()
        self._line(payload)["producto_codigo"] = "T-ISH"
        error = self._error(payload)
        self.assertEqual(error.code, "VAL_022")
        self.assertEqual(error.details[0]["codigo_odoo"], "T-HOSP")

    def test_impuesto_sin_mapeo(self):
        payload = self._payload()
        self._line(payload)["impuestos"][0]["clave"] = "IVA8"
        self.assertEqual(self._error(payload).code, "VAL_023")

    def test_37_no_deducible_dentro_de_factura(self):
        payload = self._payload()
        self._line(payload).update({"producto_id": self.p_nd.product_variant_id.id,
                                    "producto_codigo": "T-ND"})
        self.assertEqual(self._error(copy.deepcopy(payload)).code, "VAL_022")
        self._line(payload).update({"cuenta_id": self.non_deductible.id,
                                    "cuenta_codigo": self.non_deductible.code})
        _d, warnings, _s = self._add(payload)
        self.assertIn("WRN_050", self._codes(warnings))

    def test_36_tipos_por_producto(self):
        # Gasto sin uuid_fiscal → VAL_003.
        error = self._error(uuid_fiscal="")
        self.assertEqual((error.code, error.field), ("VAL_003", "uuid_fiscal"))
        # Retorno dentro de una factura → VAL_004.
        payload = self._payload()
        payload["lineas"].append(dict(self._line(payload), orden=2,
                                      producto_id=self.p_ret.product_variant_id.id,
                                      producto_codigo="T-RET"))
        self.assertEqual(self._error(payload).code, "VAL_004")
        # Retorno con otras líneas → VAL_004.
        dep = deposit_payload(self)
        dep["lineas"].append(non_deductible_payload(self)["lineas"][0])
        self.assertEqual(self._error(dep).code, "VAL_004")
        # Producto sin can_be_expensed → VAL_022.
        self.p_nd.can_be_expensed = False
        self.assertEqual(self._error(non_deductible_payload(self)).code, "VAL_022")
