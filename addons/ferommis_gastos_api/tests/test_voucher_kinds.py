"""No deducible y depósito de sobrante. Criterios 16, 34 y 36 de CLAUDE.md (sección 11)."""

import copy

from odoo.tests import TransactionCase, tagged

from ..services.errors import ApiError
from ..services.lot_service import LotService
from ..services.voucher_service import VoucherService
from .common import (
    deposit_payload, lot_payload, non_deductible_payload, setup_lot_fixtures,
    setup_voucher_fixtures, voucher_payload,
)

LOT = "FERO-LOTE-T512"


@tagged("post_install", "-at_install", "ferommis_api")
class TestVoucherKinds(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)
        setup_voucher_fixtures(cls)
        user = cls.env["res.users"].create(
            {
                "name": "DataPixel (técnico) tipos",
                "login": "datapixel.tipos.test",
                "group_ids": [
                    (4, cls.env.ref("ferommis_gastos_api.group_integracion").id),
                    (4, cls.env.ref("base.group_user").id),
                ],
            }
        )
        cls.client = cls.env["ferommis.api.client"].create(
            {"name": "DataPixel tipos", "user_id": user.id, "company_id": cls.env.company.id}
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

    def _add(self, payload, lot=LOT):
        return VoucherService(self.service_env, self.client.sudo()).add(lot, payload)

    def _error(self, payload, lot=LOT):
        with self.assertRaises(ApiError) as caught:
            self._add(payload, lot=lot)
        return caught.exception

    def _pending(self):
        self.batch.invalidate_recordset()
        return self.batch._pending_amount()

    # ------------------------------------------------------------------
    # No deducible (5.4)
    # ------------------------------------------------------------------
    def test_16_no_deducible_dos_apuntes(self):
        data, _warnings, status = self._add(non_deductible_payload(self))
        self.assertEqual(status, 201)
        self.assertEqual(data["comportamiento"], "no_deducible")
        lot_move = self.batch.statement_line_id.move_id
        self.assertEqual(data["move_id"], lot_move.id)
        self.assertEqual(data["importe"], "1499.25")
        self.assertEqual(data["lote"]["pendiente"], "20766.10")

        lines = self.env["account.move.line"].browse(data["move_line_ids"]).sorted("balance")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines.mapped("balance"), [249.25, 1250.0])
        self.assertEqual(set(lines.mapped("account_id")), {self.non_deductible})
        self.assertEqual(set(lines.mapped("partner_id")), {self.partner})
        self.assertEqual(set(lines.mapped("product_id")), {self.p_nd.product_variant_id})
        for line in lines:
            self.assertEqual(line.analytic_distribution, {str(self.analytic.id): 100.0})
            self.assertEqual(line.ferommis_external_ref, "FERO-GASTO-T1050")
        # Etiqueta: la descripción de la línea, o el concepto; y los datos adicionales.
        big, small = lines[1], lines[0]
        self.assertTrue(big.name.startswith("Casetas sin comprobante\n"))
        self.assertTrue(small.name.startswith("Casetas y propinas sin comprobante\n"))
        self.assertIn("Observacion: Viaje a planta", small.name)
        # Sin factura; la foto queda en el asiento del lote; la transitoria es del colaborador.
        self.assertFalse(self.env["account.move"].search(
            [("ferommis_external_ref", "=", "FERO-GASTO-T1050")]))
        self.assertTrue(self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", lot_move.id),
             ("name", "=", "ticket.jpg")]))
        _liq, suspense, _other = self.batch.statement_line_id._seek_for_lines()
        self.assertEqual(suspense.partner_id, self.partner)
        self.assertAlmostEqual(self._pending(), 20766.10, places=2)

    def test_no_deducible_cuenta_e_impuestos(self):
        payload = non_deductible_payload(self)
        payload["lineas"][0].update({"cuenta_id": self.other_expense.id,
                                     "cuenta_codigo": self.other_expense.code})
        self.assertEqual(self._error(payload).code, "VAL_022")
        payload = non_deductible_payload(self)
        del payload["lineas"][1]["cuenta_id"], payload["lineas"][1]["cuenta_codigo"]
        self.assertEqual(self._error(payload).code, "VAL_003")
        payload = non_deductible_payload(self)
        payload["lineas"][0]["impuestos"] = [{"clave": "IVA16", "tasa": "0.16",
                                              "importe": "1.00"}]
        self.assertEqual(self._error(payload).code, "VAL_004")
        self.assertEqual(self._error(non_deductible_payload(self, importe="1500.00")).code,
                         "VAL_030")
        self.assertAlmostEqual(self._pending(), 22265.35, places=2)

    def test_no_deducible_excede_pendiente(self):
        self._open_lot(external_id="FERO-LOTE-T600", importe="1000.00")
        error = self._error(non_deductible_payload(self), lot="FERO-LOTE-T600")
        self.assertEqual(error.code, "VAL_031")
        self.assertFalse(self.env["ferommis.gastos.voucher"].search(
            [("external_id", "=", "FERO-GASTO-T1050")]))

    def test_no_deducible_idempotente(self):
        payload = non_deductible_payload(self)
        first, _w, _s = self._add(copy.deepcopy(payload))
        again, _w, status = self._add(copy.deepcopy(payload))
        self.assertEqual(status, 200)
        self.assertEqual(again["move_line_ids"], first["move_line_ids"])
        self.assertAlmostEqual(self._pending(), 20766.10, places=2)
        payload["lineas"][1]["importe"] = "200.00"
        payload["importe"] = "1450.00"
        self.assertEqual(self._error(payload).code, "BIZ_010")

    def test_20_no_deducible_salda_el_lote(self):
        self._open_lot(external_id="FERO-LOTE-T601", importe="1499.25")
        data, _w, _s = self._add(non_deductible_payload(self), lot="FERO-LOTE-T601")
        batch = self.env["ferommis.gastos.batch"].browse(
            LotService(self.service_env, self.client.sudo()).find("FERO-LOTE-T601").id)
        self.assertEqual(data["lote"]["estado"], "conciliado")
        self.assertEqual(data["lote"]["pendiente"], "0.00")
        self.assertTrue(batch.statement_line_id.is_reconciled)

    # ------------------------------------------------------------------
    # Depósito de sobrante (5.4.1)
    # ------------------------------------------------------------------
    def test_34_deposito_antes_del_corte(self):
        data, _warnings, status = self._add(deposit_payload(self))
        self.assertEqual(status, 201)
        self.assertEqual(data["comportamiento"], "deposito")
        self.assertEqual(data["lote"]["pendiente"], "20030.35")

        deposit = self.env["account.bank.statement.line"].browse(data["statement_line_id"])
        self.assertEqual(deposit.move_id.id, data["move_id"])
        self.assertEqual(deposit.journal_id, self.journal)
        self.assertEqual(deposit.amount, 2235.0)
        self.assertEqual(str(deposit.date), "2026-11-20")
        self.assertEqual(deposit.partner_id, self.partner)
        self.assertEqual(deposit.ferommis_batch_id, self.batch)
        self.assertEqual(deposit.ferommis_line_kind, "deposito")
        self.assertIn("RETORNO DE EFECTIVO", deposit.payment_ref)
        self.assertIn("20/11/2026", deposit.payment_ref)
        self.assertIn("Ficha 004417", deposit.payment_ref)
        self.assertTrue(deposit.is_reconciled)

        dep_107 = deposit.move_id.line_ids.filtered(
            lambda l: l.account_id == self.debtor_account)
        lot_107 = self.batch.statement_line_id.move_id.line_ids.filtered(
            lambda l: l.account_id == self.debtor_account)
        self.assertEqual((dep_107.balance, lot_107.balance), (-2235.0, 2235.0))
        self.assertTrue(dep_107.reconciled and lot_107.reconciled)
        self.assertEqual(lot_107.partner_id, self.partner)
        self.assertEqual(dep_107.full_reconcile_id, lot_107.full_reconcile_id)
        self.assertTrue(self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", deposit.move_id.id),
             ("name", "=", "ficha.jpg")]))
        self.assertAlmostEqual(self._pending(), 20030.35, places=2)

        again, _w, status = self._add(deposit_payload(self))
        self.assertEqual(status, 200)
        self.assertEqual(again["statement_line_id"], deposit.id)

    def test_deposito_otro_banco_y_errores(self):
        other = self.env["account.journal"].create(
            {"name": "Banco 2 DataPixel", "code": "TFER2", "type": "bank"})
        data, _w, _s = self._add(deposit_payload(self, journal_id=other.id,
                                                 journal_code="TFER2"))
        deposit = self.env["account.bank.statement.line"].browse(data["statement_line_id"])
        self.assertEqual(deposit.journal_id, other)

        purchase = self.purchase_journal
        error = self._error(deposit_payload(self, external_id="FERO-GASTO-T1062",
                                            journal_id=purchase.id,
                                            journal_code=purchase.code))
        self.assertEqual(error.code, "VAL_022")
        error = self._error(deposit_payload(self, external_id="FERO-GASTO-T1063",
                                            importe="100.00"))
        self.assertEqual(error.code, "VAL_030")
        self.env["ir.config_parameter"].sudo().set_param(
            "ferommis_gastos_api.debtor_account_id", 0)
        error = self._error(deposit_payload(self, external_id="FERO-GASTO-T1064"))
        self.assertEqual(error.code, "VAL_022")

    def test_deposito_y_factura_en_el_mismo_lote(self):
        self._add(voucher_payload(self))
        nd, _w, _s = self._add(non_deductible_payload(self))
        data, _w, _s = self._add(deposit_payload(self))
        # Odoo recrea los apuntes de la línea al agregar otro: conservan su comprobación.
        voucher = self.env["ferommis.gastos.voucher"].search(
            [("external_id", "=", "FERO-GASTO-T1050")])
        self.assertEqual(len(voucher.move_line_ids), 2)
        self.assertEqual(set(voucher.move_line_ids.mapped("product_id")),
                         {self.p_nd.product_variant_id})
        self.assertEqual(set(voucher.move_line_ids.mapped("ferommis_external_ref")),
                         {"FERO-GASTO-T1050"})
        self.assertEqual(data["lote"]["pendiente"], "17371.10")
        detail = LotService(self.service_env, self.client.sudo()).serialize(
            self.batch, detail=True)
        self.assertEqual([c["tipo"] for c in detail["comprobaciones"]],
                         ["factura", "no_deducible", "deposito"])
        # La comprobación de otro tipo con la misma referencia, a otro lote → BIZ_013.
        self._open_lot(external_id="FERO-LOTE-T602", importe="5000.00")
        self.assertEqual(self._error(deposit_payload(self), lot="FERO-LOTE-T602").code,
                         "BIZ_013")
