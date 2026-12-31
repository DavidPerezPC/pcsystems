"""Rutas de lotes y catálogo de punta a punta, con firma. Criterios 6, 7, 38 y 39."""

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import FerommisApiCase, lot_payload, setup_lot_fixtures


@tagged("post_install", "-at_install", "ferommis_api")
class TestApiLotes(FerommisApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)

    def test_abre_y_consulta_lote(self):
        status, body = self._call("/lotes", lot_payload(self.journal), method="POST")
        self.assertEqual(status, 201, body)
        self.assertEqual(body["data"]["pendiente"], "22265.35")
        self.assertEqual(body["data"]["estado"], "abierto")

        # Reenvío idéntico con otra clave de idempotencia: 200 con el mismo lote.
        status, again = self._call("/lotes", lot_payload(self.journal), method="POST")
        self.assertEqual(status, 200, again)
        self.assertEqual(again["data"]["batch_id"], body["data"]["batch_id"])

        status, detail = self._call("/lotes/FERO-LOTE-T512")
        self.assertEqual(status, 200, detail)
        self.assertEqual(detail["data"]["statement_line_id"], body["data"]["statement_line_id"])

    def test_lote_inexistente(self):
        status, body = self._call("/lotes/NO-EXISTE")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "NOT_FOUND")

    def test_colaborador_sin_mapeo(self):
        missing_id = self.collaborator.search([], order="id desc", limit=1).id + 1000
        status, body = self._call(
            "/lotes", lot_payload(self.journal, colaborador_id=missing_id), method="POST"
        )
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "VAL_021")

    def test_colaborador_clave_desactualizada(self):
        """El ID decide; la clave que no corresponde se reporta con la vigente."""
        status, body = self._call(
            "/lotes", lot_payload(self.journal, colaborador_codigo="COL-VIEJA"), method="POST"
        )
        self.assertEqual(status, 422, body)
        self.assertEqual(body["error"]["code"], "VAL_022")
        detail = body["error"]["details"][0]
        self.assertEqual((detail["tipo"], detail["codigo_odoo"]), ("colaborador", "COL-T01"))

    def test_colaborador_par_incompleto(self):
        payload = lot_payload(self.journal)
        del payload["colaborador_id"]
        status, body = self._call("/lotes", payload, method="POST")
        self.assertEqual(status, 422, body)
        self.assertEqual(body["error"]["code"], "VAL_003")

    def test_rutas_pendientes_responden_srv_002(self):
        for path in ("/lotes/X/cierre", "/lotes/X/corte",
                     "/lotes/X/comprobaciones/Y/reversion"):
            status, body = self._call(path, {}, method="POST")
            self.assertEqual(status, 501, path)
            self.assertEqual(body["error"]["code"], "SRV_002")


@tagged("post_install", "-at_install", "ferommis_api")
class TestCatalogo(FerommisApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        setup_lot_fixtures(cls)
        Account = cls.env["account.account"]
        company = cls.env.company
        cls.expense_account = Account.search(
            [("account_type", "=", "expense"), ("company_ids", "in", company.id)], limit=1
        )
        cls.non_deductible = Account.search(
            [("account_type", "=", "expense"), ("company_ids", "in", company.id),
             ("id", "!=", cls.expense_account.id)],
            limit=1,
        )
        cls.env["ir.config_parameter"].sudo().set_param(
            "ferommis_gastos_api.non_deductible_account_id", cls.non_deductible.id
        )
        Template = cls.env["product.template"]
        cls.published = Template.create(
            {"name": "Hospedaje prueba DP", "type": "service", "can_be_expensed": True,
             "ferommis_codigo": "T-HOSP", "property_account_expense_id": cls.expense_account.id}
        )
        cls.without_code = Template.create(
            {"name": "Gasto sin clave DP", "type": "service", "can_be_expensed": True,
             "property_account_expense_id": cls.expense_account.id}
        )
        cls.not_expensed = Template.create(
            {"name": "Con clave sin gasto DP", "type": "service", "can_be_expensed": False,
             "ferommis_codigo": "T-OFF", "property_account_expense_id": cls.expense_account.id}
        )

    def _new(self, **vals):
        base = {"name": "Producto DP", "type": "service", "can_be_expensed": True,
                "property_account_expense_id": self.expense_account.id}
        base.update(vals)
        return self.env["product.template"].create(base)

    def test_38_lista_solo_publicados(self):
        status, body = self._call("/catalogos")
        self.assertEqual(status, 200, body)
        products = {p["codigo"]: p for p in body["data"]["productos"]}
        self.assertIn("T-HOSP", products)
        self.assertNotIn("T-OFF", products)
        self.assertEqual(products["T-HOSP"]["comportamiento"], "gasto")
        self.assertEqual(products["T-HOSP"]["cuenta"]["codigo"], self.expense_account.code)
        self.assertTrue(products["T-HOSP"]["activo"])
        self.assertTrue(all(p["codigo"] for p in body["data"]["productos"]))
        self.assertEqual(body["data"]["cuenta_no_deducibles"]["codigo"], self.non_deductible.code)
        self.assertIn("COL-T01", [c["codigo"] for c in body["data"]["colaboradores"]])
        self.assertIn("T99001", [a["codigo"] for a in body["data"]["analiticas"]])

    def test_38_ids_para_el_par_id_clave(self):
        """5.1.2: todo lo que DataPixel puede referir sale con su ID de Odoo."""
        status, body = self._call("/catalogos")
        self.assertEqual(status, 200, body)
        data = body["data"]
        product = next(p for p in data["productos"] if p["codigo"] == "T-HOSP")
        # El ID es el de product.product: lo que lleva la línea de la factura.
        self.assertEqual(product["id"], self.published.product_variant_id.id)
        self.assertEqual(product["cuenta"]["id"], self.expense_account.id)
        self.assertEqual(data["cuenta_no_deducibles"]["id"], self.non_deductible.id)
        self.assertIn(
            {"id": self.expense_account.id, "codigo": self.expense_account.code,
             "nombre": self.expense_account.name},
            data["cuentas"],
        )
        self.assertTrue(all(c["id"] and c["codigo"] for c in data["cuentas"]))
        analytic = next(a for a in data["analiticas"] if a["codigo"] == "T99001")
        self.assertEqual(analytic["id"], self.analytic.id)
        collaborator = next(c for c in data["colaboradores"] if c["codigo"] == "COL-T01")
        self.assertEqual(collaborator["id"], self.collaborator.id)
        self.assertEqual(
            (collaborator["analitica_id"], collaborator["analitica_codigo"]),
            (self.analytic.id, "T99001"),
        )
        journal = next(j for j in data["diarios"] if j["codigo"] == "TFERO")
        self.assertEqual(journal["id"], self.journal.id)
        brand = self.env["fleet.vehicle.model.brand"].create({"name": "Marca cat DP"})
        model = self.env["fleet.vehicle.model"].create({"name": "Van DP", "brand_id": brand.id})
        vehicle = self.env["fleet.vehicle"].create({"model_id": model.id})
        status, body = self._call("/catalogos")
        item = next(v for v in body["data"]["vehiculos"] if v["id"] == vehicle.id)
        self.assertEqual(item["codigo"], vehicle.name)
        self.assertIsNone(item["placa"])

    def test_38_desde_incluye_despublicados(self):
        # write_date toma la hora de inicio de la transacción de prueba: se pide desde
        # una fecha fija anterior. Solo los productos de la prueba tienen clave.
        status, body = self._call("/catalogos?desde=2020-01-01T00:00:00Z")
        self.assertEqual(status, 200, body)
        products = {p["codigo"]: p for p in body["data"]["productos"]}
        self.assertTrue(products["T-HOSP"]["activo"])
        self.assertFalse(products["T-OFF"]["activo"])

    def test_38_desde_invalido(self):
        status, body = self._call("/catalogos?desde=ayer")
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "VAL_004")

    def test_39_no_deducible_con_otra_cuenta(self):
        with self.assertRaises(ValidationError):
            self._new(ferommis_codigo="T-ND1", ferommis_behavior="no_deducible")
        product = self._new(ferommis_codigo="T-ND2", ferommis_behavior="no_deducible",
                            property_account_expense_id=self.non_deductible.id)
        self.assertTrue(product.ferommis_published)

    def test_39_clave_repetida(self):
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception):
            with self.env.cr.savepoint():
                self._new(ferommis_codigo="T-HOSP")

    def test_39_un_solo_retorno(self):
        self._new(ferommis_codigo="T-RET1", ferommis_behavior="retorno")
        with self.assertRaises(ValidationError):
            self._new(ferommis_codigo="T-RET2", ferommis_behavior="retorno")

    def test_39_sin_cuenta_de_gasto(self):
        category = self.env["product.category"].create({"name": "Categoría DP sin cuenta"})
        category.property_account_expense_categ_id = False
        with self.assertRaises(ValidationError):
            self._new(ferommis_codigo="T-NOACC", categ_id=category.id,
                      property_account_expense_id=False)

    def test_39_gasto_sin_clave_no_se_valida(self):
        """`hr_expense` marca sus productos como gasto: sin clave no se les exige nada."""
        category = self.env["product.category"].create({"name": "Categoría DP sin cuenta 2"})
        category.property_account_expense_categ_id = False
        product = self._new(categ_id=category.id, property_account_expense_id=False)
        self.assertFalse(product.ferommis_published)
