"""El lote como línea de extracto. Criterios 6–9 de CLAUDE.md (sección 11)."""

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..services.errors import ApiError
from ..services.lot_service import LotService
from .common import lot_payload, setup_lot_fixtures


@tagged("post_install", "-at_install", "ferommis_api")
class TestLotService(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)
        user = cls.env["res.users"].create(
            {
                "name": "DataPixel (técnico) lotes",
                "login": "datapixel.lotes.test",
                "group_ids": [
                    (4, cls.env.ref("ferommis_gastos_api.group_integracion").id),
                    (4, cls.env.ref("base.group_user").id),
                ],
            }
        )
        cls.client = cls.env["ferommis.api.client"].create(
            {"name": "DataPixel lotes", "user_id": user.id, "company_id": cls.env.company.id}
        )
        # Como en la API: el servicio corre con el usuario técnico.
        cls.service_env = cls.env(user=user)

    def _service(self):
        # El decorador resuelve el cliente con sudo(); el servicio lo recibe igual.
        return LotService(self.service_env, self.client.sudo())

    def _error(self, payload):
        with self.assertRaises(ApiError) as caught:
            self._service().open(payload)
        return caught.exception

    # ------------------------------------------------------------------
    def test_06_abre_lote(self):
        """Línea por −importe, contacto colaborador, todo el importe en la transitoria."""
        data, _warnings, status = self._service().open(lot_payload(self.journal))
        self.assertEqual(status, 201)
        batch = self.env["ferommis.gastos.batch"].browse(data["batch_id"])
        line = batch.statement_line_id

        self.assertEqual(line.amount, -22265.35)
        self.assertEqual(line.partner_id, self.partner)
        self.assertEqual(line.journal_id, self.journal)
        self.assertEqual(line.ferommis_line_kind, "lote")
        self.assertEqual(line.ferommis_batch_id, batch)
        self.assertFalse(line.is_reconciled)

        liquidity, suspense, other = line._seek_for_lines()
        self.assertEqual(liquidity.account_id, self.journal.default_account_id)
        self.assertEqual(suspense.account_id, self.journal.suspense_account_id)
        self.assertAlmostEqual(sum(suspense.mapped("balance")), 22265.35)
        self.assertFalse(other)

        self.assertEqual(batch.state, "abierto")
        self.assertEqual(batch.amount_pending, 22265.35)
        self.assertEqual(batch.amount_checked, 0.0)
        self.assertEqual(data["pendiente"], "22265.35")
        self.assertEqual(data["comprobado"], "0.00")
        self.assertEqual(data["move_name"], line.move_id.name)

    def test_06_descripcion_por_omision(self):
        data, _w, _s = self._service().open(lot_payload(self.journal, descripcion=""))
        batch = self.env["ferommis.gastos.batch"].browse(data["batch_id"])
        self.assertIn("COLABORADOR PRUEBA", batch.statement_line_id.payment_ref)

    def test_07_reenvio_identico(self):
        first, _w, _s = self._service().open(lot_payload(self.journal))
        second, _w, status = self._service().open(
            lot_payload(self.journal, descripcion="Otra descripción")
        )
        self.assertEqual(status, 200)
        self.assertEqual(second["batch_id"], first["batch_id"])
        lines = self.env["account.bank.statement.line"].search(
            [("ferommis_external_ref", "=", "FERO-LOTE-T512")]
        )
        self.assertEqual(len(lines), 1)

    def test_07_reenvio_con_otro_importe(self):
        self._service().open(lot_payload(self.journal))
        error = self._error(
            lot_payload(self.journal, importe="22000.00", fecha="2026-11-16")
        )
        self.assertEqual(error.code, "BIZ_011")
        self.assertEqual({d["campo"] for d in error.details}, {"importe", "fecha"})

    def test_08_colaborador_sin_mapeo(self):
        missing_id = self.collaborator.search([], order="id desc", limit=1).id + 1000
        error = self._error(
            lot_payload(self.journal, colaborador_id=missing_id, journal_code="NOPE")
        )
        self.assertEqual(error.code, "VAL_021")
        self.assertEqual(len(error.details), 2, "reporta colaborador y diario juntos")
        self.assertFalse(
            self.env["ferommis.gastos.batch"].search([("external_id", "=", "FERO-LOTE-T512")])
        )

    def test_08_clave_automatica_del_colaborador(self):
        """Odoo pone la clave: sin código (o con el «Nuevo» del formulario) toma la secuencia."""
        Map = self.env["ferommis.collaborator.map"]
        vals = {"partner_id": self.partner.id, "analytic_account_id": self.analytic.id}
        first = Map.create(dict(vals))
        second = Map.create(dict(vals, codigo=Map.default_get(["codigo"])["codigo"]))
        for record in (first, second):
            self.assertRegex(record.codigo, r"^COL-\d{4,}$")
        self.assertNotEqual(first.codigo, second.codigo)
        self.assertEqual(Map.create(dict(vals, codigo="MANUAL-1")).codigo, "MANUAL-1")

    def test_08_diario_inexistente_o_de_compras(self):
        missing_id = self.env["account.journal"].search([], order="id desc", limit=1).id + 1000
        error = self._error(lot_payload(self.journal, journal_id=missing_id))
        self.assertEqual(error.code, "VAL_022")
        error = self._error(lot_payload(self.purchase_journal))
        self.assertEqual(error.code, "VAL_022")
        self.assertIn("motivo", error.details[0])
        self.assertFalse(
            self.env["account.bank.statement.line"].search(
                [("ferommis_external_ref", "=", "FERO-LOTE-T512")]
            )
        )

    def test_08_id_y_clave_no_corresponden(self):
        """5.1.2: el ID manda, la clave confirma. Otra clave → VAL_022 con la vigente."""
        error = self._error(lot_payload(self.journal, journal_code="BAJIO"))
        self.assertEqual(error.code, "VAL_022")
        self.assertEqual(error.details[0]["codigo_odoo"], "TFERO")
        self.assertEqual(error.details[0]["id"], self.journal.id)

    def test_08_par_incompleto(self):
        """5.1.2: ID y clave son obligatorios los dos."""
        payload = lot_payload(self.journal)
        del payload["journal_id"]
        error = self._error(payload)
        self.assertEqual((error.code, error.field), ("VAL_003", "journal_id"))
        payload = lot_payload(self.journal)
        del payload["journal_code"]
        error = self._error(payload)
        self.assertEqual((error.code, error.field), ("VAL_003", "journal_code"))
        for bad in ("12", 1.0, True, 0):
            error = self._error(lot_payload(self.journal, journal_id=bad))
            self.assertEqual(error.code, "VAL_004", bad)

    def test_08_reenvio_con_otro_diario(self):
        other = self.journal.copy({"name": "Banco prueba DataPixel 2", "code": "TFER2"})
        self._service().open(lot_payload(self.journal))
        error = self._error(lot_payload(other))
        self.assertEqual(error.code, "BIZ_011")
        self.assertEqual({d["campo"] for d in error.details}, {"journal_id", "journal_code"})

    def test_08_referencia_con_linea_ajena(self):
        """Una línea capturada a mano con la misma referencia no se toca: BIZ_011."""
        manual = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": "2026-11-15",
                "payment_ref": "captura manual",
                "amount": -10.0,
                "ferommis_external_ref": "FERO-LOTE-T512",
            }
        )
        self.assertEqual(self._error(lot_payload(self.journal)).code, "BIZ_011")
        self.assertTrue(manual.exists())

    def test_09_autoconciliacion_excluye_lotes(self):
        """V11: el cron no toca la línea del lote, pero sí las demás."""
        data, _w, _s = self._service().open(lot_payload(self.journal, importe="1500.00"))
        lot_line = self.env["ferommis.gastos.batch"].browse(data["batch_id"]).statement_line_id
        # Factura del colaborador por el mismo importe: candidata natural del cron.
        expense = self.env["account.account"].search(
            [("account_type", "=", "expense"), ("company_ids", "in", self.env.company.id)],
            limit=1,
        )
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.partner.id,
                "invoice_date": "2026-11-14",
                "date": "2026-11-14",
                "ref": "FERO-LOTE-T512",
                "invoice_line_ids": [
                    (0, 0, {"name": "Gasto", "quantity": 1, "price_unit": 1500.0,
                            "account_id": expense.id, "tax_ids": [(6, 0, [])]})
                ],
            }
        )
        bill.action_post()
        other_line = self.env["account.bank.statement.line"].create(
            {"journal_id": self.journal.id, "date": "2026-11-15",
             "payment_ref": "otra", "amount": -1.0}
        )

        (lot_line | other_line)._try_auto_reconcile_statement_lines()

        self.assertFalse(lot_line.is_reconciled)
        self.assertEqual(bill.payment_state, "not_paid")
        self.assertTrue(lot_line.cron_last_check, "marcada para que el cron no la repita")
        self.assertTrue(other_line.cron_last_check, "las demás líneas siguen al cron")

    def test_lineas_del_lote_no_se_borran(self):
        data, _w, _s = self._service().open(lot_payload(self.journal))
        line = self.env["ferommis.gastos.batch"].browse(data["batch_id"]).statement_line_id
        with self.assertRaises(UserError):
            line.unlink()
        self.assertTrue(line.exists())

    def test_consulta(self):
        self._service().open(lot_payload(self.journal))
        data, _w = self._service().get("FERO-LOTE-T512")
        self.assertEqual(data["estado"], "abierto")
        self.assertEqual(data["comprobaciones"], [])
        self.assertFalse(data["conciliado"])
        with self.assertRaises(ApiError) as caught:
            self._service().get("NO-EXISTE")
        self.assertEqual(caught.exception.code, "NOT_FOUND")
