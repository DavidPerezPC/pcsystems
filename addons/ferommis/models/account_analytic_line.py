# -*- coding: utf-8 -*-

from odoo import api, fields, models

# En 2026 se reclasificaron productos de categoría. Los apuntes analíticos con
# fecha anterior conservan la categoría que tenía el producto antes de ese año.
CATEGORY_CUTOFF_DATE = fields.Date.to_date('2026-01-01')


class AccountAnalyticLine(models.Model):
    _inherit = 'account.analytic.line'

    # Nativo: related='product_id.categ_id' sin almacenar.
    product_category = fields.Many2one(
        'product.category',
        string='Product Category',
        related=None,
        compute='_compute_product_category',
        store=True,
        readonly=True,
        index='btree_not_null',
    )

    # No depende de product_id.categ_id a propósito: un cambio de categoría en
    # el producto no debe reescribir los apuntes que ya existen.
    @api.depends('product_id', 'date')
    def _compute_product_category(self):
        old_lines = self.filtered(
            lambda line: line.product_id and line.date and line.date < CATEGORY_CUTOFF_DATE
        )
        previous_categories = self._get_categories_before_cutoff(
            old_lines.product_id.product_tmpl_id
        )
        for line in self:
            template = line.product_id.product_tmpl_id
            if line in old_lines and template.id in previous_categories:
                line.product_category = previous_categories[template.id]
            else:
                line.product_category = line.product_id.categ_id

    @api.model
    def _get_categories_before_cutoff(self, templates):
        """Categoría que tenía cada plantilla antes de la fecha de corte, según
        el historial de cambios. Solo incluye las que cambiaron desde entonces.

        :return: dict {product.template id: product.category id o False}
        """
        if not templates:
            return {}
        field = self.env['ir.model.fields']._get('product.template', 'categ_id')
        # Historial de solo lectura; el usuario puede no tener acceso a él.
        trackings = self.env['mail.tracking.value'].sudo().search([
            ('field_id', '=', field.id),
            ('mail_message_id.model', '=', 'product.template'),
            ('mail_message_id.res_id', 'in', templates.ids),
            ('mail_message_id.date', '>=', CATEGORY_CUTOFF_DATE),
        ])
        categories = {}
        for tracking in trackings.sorted(lambda t: (t.mail_message_id.date, t.id)):
            # El valor anterior del primer cambio es el vigente antes del corte.
            categories.setdefault(
                tracking.mail_message_id.res_id, tracking.old_value_integer
            )
        existing = set(
            self.env['product.category'].sudo().browse(
                {categ_id for categ_id in categories.values() if categ_id}
            ).exists().ids
        )
        return {
            template_id: categ_id
            for template_id, categ_id in categories.items()
            if categ_id in existing
        }
