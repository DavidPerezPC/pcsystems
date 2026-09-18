# -*- coding: utf-8 -*-

from collections import defaultdict

from odoo import _, api, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    def _post(self, soft=True):
        # Antes del super, igual que lo hacía Odoo 16: el CFDI se genera después de
        # publicar y tiene que encontrar el pedimento ya escrito en la línea.
        self._ferommis_assign_customs_numbers()
        return super()._post(soft=soft)

    def action_ferommis_assign_customs_numbers(self):
        """Recalcula el pedimento de las facturas seleccionadas.

        Sirve para el caso en que la entrega se validó después de haber publicado la
        factura. Solo tiene efecto sobre el CFDI si todavía no se ha timbrado.
        """
        assigned, labeled = self._ferommis_assign_customs_numbers()
        if not assigned and not labeled:
            raise UserError(_(
                "No hubo nada que asignar. Si la línea no tiene pedimento, revise que la "
                "entrega esté validada y que la recepción de la mercancía tenga su costo en "
                "destino con número de pedimento. Si ya lo tiene, la fecha ya estaba en la "
                "etiqueta o el número no corresponde a ningún costo en destino."))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Pedimentos asignados"),
                "message": _(
                    "Pedimento asignado en %(assigned)s línea(s); fecha agregada a la "
                    "etiqueta en %(labeled)s línea(s).", assigned=assigned, labeled=labeled),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def _ferommis_assign_customs_numbers(self):
        """Escribe el pedimento en las líneas que aún no lo tienen y completa la fecha en
        la etiqueta de las que ya lo traen. Devuelve (líneas asignadas, etiquetas completadas)."""
        product_lines = self.filtered(
            lambda m: m.is_sale_document() and m.company_id.country_code == "MX"
        ).invoice_line_ids.filtered(lambda l: l.display_type == "product" and l.product_id)
        lines = product_lines.filtered(lambda l: not l.l10n_mx_edi_customs_number)
        assigned = self._ferommis_assign_from_origins(lines) if lines else 0
        labeled = self._ferommis_complete_labels(product_lines - lines)
        return assigned, labeled

    def _ferommis_complete_labels(self, lines):
        """Agrega la fecha a la etiqueta de líneas que ya traen pedimento (asignado antes
        de esta versión o capturado a mano). No toca el número. Devuelve cuántas."""
        if not lines:
            return 0
        costs = self.env["stock.landed.cost"].sudo().search([
            ("state", "=", "done"),
            ("l10n_mx_edi_customs_number", "!=", False),
        ])
        cost_by_number = {c.l10n_mx_edi_customs_number.strip(): c for c in costs}
        labeled = 0
        for line in lines:
            line_costs = [
                cost_by_number[number]
                for number in line._l10n_mx_edi_get_custom_numbers()
                if number in cost_by_number
            ]
            if not line_costs:
                continue
            new_label = self._ferommis_label_with_customs(line.name, line_costs)
            if new_label != line.name:
                line._ferommis_write_label(new_label)
                labeled += 1
        return labeled

    def _ferommis_assign_from_origins(self, lines):
        """Resuelve el pedimento de cada línea a partir de sus capas PEPS. Devuelve cuántas."""

        # Un solo recorrido por todas las líneas para no consultar por factura.
        origins_by_line = lines._ferommis_customs_origins()
        all_in_moves = self.env["stock.move"].browse(
            {origin.in_move_id.id for origins in origins_by_line.values() for origin in origins})
        costs_by_move = all_in_moves._ferommis_landed_costs_with_customs()

        assigned = 0
        for line in lines:
            qty_by_number = defaultdict(float)
            cost_by_number = {}
            for origin in origins_by_line.get(line.id, self.env["ferommis.customs.origin"]):
                cost = costs_by_move.get(origin.in_move_id.id)
                if cost:
                    qty_by_number[cost.l10n_mx_edi_customs_number] += origin.quantity
                    cost_by_number.setdefault(cost.l10n_mx_edi_customs_number, cost)
            if not qty_by_number:
                continue
            # El más representativo primero: es el que el CFDI muestra al principio.
            numbers = sorted(qty_by_number, key=lambda n: (-qty_by_number[n], n))
            line.l10n_mx_edi_customs_number = ",".join(numbers)
            line._ferommis_write_label(self._ferommis_label_with_customs(
                line.name, [cost_by_number[n] for n in numbers]))
            assigned += 1
        return assigned

    @api.model
    def _ferommis_label_with_customs(self, label, costs):
        """Agrega al final de la etiqueta una línea por pedimento con su fecha.

        La etiqueta de la línea es la Descripcion del concepto en el CFDI 4.0, y desde la
        versión 3.3 el nodo InformacionAduanera ya no lleva fecha ni aduana; ponerla aquí
        es la única forma de que quede en el comprobante.
        """
        extra = []
        for cost in costs:
            date = cost._ferommis_customs_date()
            text = _("Pedimento %s", cost.l10n_mx_edi_customs_number)
            if date:
                text = _("Pedimento %(number)s del %(date)s",
                         number=cost.l10n_mx_edi_customs_number, date=date.strftime("%d/%m/%Y"))
            if text not in (label or ""):
                extra.append(text)
        if not extra:
            return label
        return "\n".join(filter(None, [(label or "").rstrip()] + extra))


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # Campos de importe que ningún cambio de etiqueta debe recalcular.
    _FEROMMIS_PROTECTED_ON_LABEL = ("price_unit", "discount", "tax_ids")

    def _ferommis_write_label(self, label):
        """Escribe la etiqueta sin que se recalcule el precio.

        bi_manual_currency_exchange_rate declara `_compute_price_unit` con dependencia
        en `name`, así que cualquier cambio de etiqueta vuelve a tomar el precio de la
        lista del producto, que en FEROMMIS es cero. La factura ya trae el precio
        pactado en el pedido: aquí solo se documenta el pedimento, nunca se reprecia.
        """
        fields_to_protect = [self._fields[f] for f in self._FEROMMIS_PROTECTED_ON_LABEL if f in self._fields]
        with self.env.protecting(fields_to_protect, self):
            self.name = label

    def _ferommis_customs_origins(self):
        """Capas PEPS que surtieron cada línea de factura, por id de línea."""
        sale_lines = self.sale_line_ids
        if not sale_lines:
            return {}
        origins = self.env["ferommis.customs.origin"].sudo().search([
            ("out_move_id.sale_line_id", "in", sale_lines.ids),
            ("out_move_id.state", "=", "done"),
        ])
        by_sale_line = defaultdict(lambda: self.env["ferommis.customs.origin"].sudo())
        for origin in origins:
            by_sale_line[origin.out_move_id.sale_line_id.id] |= origin

        result = {}
        for line in self:
            matched = self.env["ferommis.customs.origin"].sudo()
            for sale_line in line.sale_line_ids:
                matched |= by_sale_line.get(sale_line.id, matched.browse())
            if matched:
                result[line.id] = matched
        return result
