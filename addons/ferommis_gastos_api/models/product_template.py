"""Catálogo de productos para DataPixel. Sección 5.1.1 y 10 de CLAUDE.md.

Un producto entra al catálogo cuando tiene `can_be_expensed` (acuerdo con FEROMMIS)
y una clave `ferommis_codigo`. Las restricciones solo aplican a esos productos:
`hr_expense` crea productos propios con `can_be_expensed` encendido y exigirles una
clave rompería la actualización de ese módulo.
"""

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

BEHAVIORS = [
    ("gasto", "Gasto"),
    ("no_deducible", "No deducible"),
    ("retorno", "Retorno de efectivo"),
]

PARAM = "ferommis_gastos_api."


class ProductTemplate(models.Model):
    _inherit = "product.template"

    ferommis_codigo = fields.Char(
        string="Clave DataPixel",
        copy=False,
        index=True,
        help="Clave con la que DataPixel manda este producto en las líneas de una "
        "comprobación. Junto con «Puede ser un gasto», publica el producto en el "
        "catálogo de DataPixel.",
    )
    ferommis_behavior = fields.Selection(
        BEHAVIORS,
        string="Comportamiento DataPixel",
        default="gasto",
        required=True,
        help="Gasto: línea de factura con CFDI. No deducible: apunte a la cuenta de "
        "no deducibles, con o sin CFDI. Retorno: depósito del sobrante del reembolso.",
    )
    ferommis_published = fields.Boolean(
        string="Publicado en DataPixel",
        compute="_compute_ferommis_published",
        search="_search_ferommis_published",
    )

    # company_id puede ser nulo (producto compartido): COALESCE para que dos
    # productos compartidos no puedan repetir clave.
    _ferommis_codigo_uniq = models.UniqueIndex(
        "(ferommis_codigo, COALESCE(company_id, 0)) WHERE ferommis_codigo IS NOT NULL",
        "Ya existe un producto con esa clave DataPixel.",
    )

    @api.depends("can_be_expensed", "ferommis_codigo")
    def _compute_ferommis_published(self):
        for template in self:
            template.ferommis_published = bool(
                template.can_be_expensed and template.ferommis_codigo
            )

    def _search_ferommis_published(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            return NotImplemented
        published = [("can_be_expensed", "=", True), ("ferommis_codigo", "!=", False)]
        if (operator == "=") == value:
            return published
        return ["|", ("can_be_expensed", "=", False), ("ferommis_codigo", "=", False)]

    # ------------------------------------------------------------------
    @api.onchange("ferommis_codigo")
    def _onchange_ferommis_codigo(self):
        if self.ferommis_codigo:
            self.ferommis_codigo = self.ferommis_codigo.strip()

    def _ferommis_expense_account(self):
        """Cuenta de gasto explícita: la del producto o la de su categoría.

        No se usa `_get_product_accounts()` tal cual porque cae al final en la cuenta
        de gastos de la compañía (601.84.001 en FEROMMIS), y un producto sin cuenta
        propia terminaría ahí sin que nadie lo decidiera.
        """
        self.ensure_one()
        return self.property_account_expense_id or self._get_category_account(
            "property_account_expense_categ_id"
        )

    @api.model
    def _ferommis_non_deductible_account(self):
        account_id = int(
            self.env["ir.config_parameter"]
            .sudo()
            .get_param(PARAM + "non_deductible_account_id", 0)
        )
        return self.env["account.account"].browse(account_id).exists()

    @api.constrains(
        "can_be_expensed",
        "ferommis_codigo",
        "ferommis_behavior",
        "property_account_expense_id",
        "categ_id",
    )
    def _check_ferommis_catalog(self):
        non_deductible = self._ferommis_non_deductible_account()
        for template in self.filtered("ferommis_published"):
            if template.ferommis_behavior == "retorno":
                continue
            account = template._ferommis_expense_account()
            if not account:
                raise ValidationError(
                    _(
                        "El producto «%s» está publicado en DataPixel y no tiene cuenta "
                        "de gasto, ni propia ni de su categoría.",
                        template.display_name,
                    )
                )
            if (
                template.ferommis_behavior == "no_deducible"
                and non_deductible
                and account != non_deductible
            ):
                raise ValidationError(
                    _(
                        "El producto no deducible «%(prod)s» debe usar la cuenta de no "
                        "deducibles %(nd)s; tiene %(acc)s.",
                        prod=template.display_name,
                        nd=non_deductible.code,
                        acc=account.code,
                    )
                )

        retornos = self.filtered(
            lambda t: t.ferommis_published and t.ferommis_behavior == "retorno"
        )
        for template in retornos:
            count = self.search_count(
                [
                    ("ferommis_published", "=", True),
                    ("ferommis_behavior", "=", "retorno"),
                    ("company_id", "in", [template.company_id.id, False]),
                ]
            )
            if count > 1:
                raise ValidationError(
                    _("Solo puede haber un producto de retorno publicado en DataPixel.")
                )
