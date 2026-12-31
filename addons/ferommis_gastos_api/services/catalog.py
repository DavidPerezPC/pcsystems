"""`GET /catalogos`: lo que DataPixel muestra al colaborador. Sección 6.7 de CLAUDE.md."""

from odoo import _

from .errors import ApiError
from .schemas import to_datetime

PARAM = "ferommis_gastos_api."


class CatalogService:

    def __init__(self, env, client):
        self.env = env
        self.company = client.company_id

    def build(self, desde=None):
        since = to_datetime(desde, "desde") if desde else None
        if desde and not since:
            raise ApiError("VAL_004", _("desde no es una fecha ISO 8601"), field="desde")
        non_deductible = self.env["product.template"]._ferommis_non_deductible_account()
        return {
            "productos": self._products(since),
            "cuenta_no_deducibles": self._account(non_deductible),
            "cuentas": self._accounts(),
            "colaboradores": self._collaborators(),
            "analiticas": self._analytics(),
            "diarios": self._journals(),
            "vehiculos": self._vehicles(),
            "impuestos": self._taxes(),
        }, []

    # ------------------------------------------------------------------
    def _products(self, since):
        """Productos publicados: `can_be_expensed` + clave DataPixel (5.1.1).

        Con `desde`, además de los publicados modificados desde esa fecha, se mandan
        los que tienen clave y dejaron de estar publicados o se archivaron, con
        `activo: false`, para que DataPixel los quite de su lista.
        """
        Template = self.env["product.template"].with_company(self.company)
        company_domain = [("company_id", "in", [self.company.id, False])]
        if since:
            templates = Template.with_context(active_test=False).search(
                company_domain
                + [("ferommis_codigo", "!=", False), ("write_date", ">=", since)],
                order="ferommis_codigo",
            )
        else:
            templates = Template.search(
                company_domain + [("ferommis_published", "=", True)], order="ferommis_codigo"
            )

        tax_keys = {
            item.tax_id.id: item.clave
            for item in self.env["ferommis.tax.map"].search(
                [("company_id", "=", self.company.id)]
            )
        }
        result = []
        for template in templates:
            account = template._ferommis_expense_account()
            result.append(
                {
                    # La línea de factura lleva product.product: se manda la variante
                    # principal. Los productos con variantes quedan fuera (5.1.1).
                    "id": template.product_variant_id.id
                    or template.with_context(active_test=False).product_variant_ids[:1].id,
                    "codigo": template.ferommis_codigo,
                    "nombre": template.name,
                    "comportamiento": template.ferommis_behavior,
                    "cuenta": self._account(account),
                    "impuestos": sorted(
                        {
                            tax_keys[tax.id]
                            for tax in template.supplier_taxes_id
                            if tax.id in tax_keys
                        }
                    ),
                    "activo": bool(template.active and template.ferommis_published),
                }
            )
        return result

    def _account(self, account):
        account = account.with_company(self.company)
        if not account:
            return None
        return {"id": account.id, "codigo": account.code, "nombre": account.name}

    def _accounts(self):
        """Cuentas de gasto que puede traer una línea (`cuenta_id`, propina)."""
        accounts = self.env["account.account"].with_company(self.company).search(
            [
                ("company_ids", "in", self.company.id),
                ("account_type", "in", ("expense", "expense_direct_cost")),
            ],
            order="code",
        )
        return [self._account(item) for item in accounts]

    def _collaborators(self):
        return [
            {
                "id": item.id,
                "codigo": item.codigo,
                "nombre": item.nombre or item.partner_id.name or "",
                "analitica_id": item.analytic_account_id.id or None,
                "analitica_codigo": item.analytic_account_id.code or None,
            }
            for item in self.env["ferommis.collaborator.map"].search(
                [("company_id", "=", self.company.id)], order="id"
            )
        ]

    def _analytics(self):
        accounts = self.env["account.analytic.account"].search(
            [("code", "!=", False), ("company_id", "in", [self.company.id, False])],
            order="code",
        )
        return [
            {"id": item.id, "codigo": item.code, "nombre": item.name, "plan": item.plan_id.name}
            for item in accounts
        ]

    def _journals(self):
        journals = self.env["account.journal"].search(
            [("company_id", "=", self.company.id), ("type", "in", ("bank", "cash"))]
        )
        return [
            {"id": item.id, "codigo": item.code, "nombre": item.name, "tipo": item.type}
            for item in journals
        ]

    def _vehicles(self):
        """Flotilla de Odoo (account_fleet): `vehiculo_id` + `vehiculo_codigo` en las líneas.

        La clave es el nombre del vehículo en Odoo: varios no tienen placa.
        """
        vehicles = self.env["fleet.vehicle"].search(
            [("company_id", "in", [self.company.id, False])], order="name"
        )
        return [
            {"id": item.id, "codigo": item.name, "placa": item.license_plate or None,
             "modelo": item.model_id.display_name or None}
            for item in vehicles
        ]

    def _taxes(self):
        return [
            {"clave": item.clave, "tasa": "%.6f" % item.tasa}
            for item in self.env["ferommis.tax.map"].search(
                [("company_id", "=", self.company.id)]
            )
        ]
