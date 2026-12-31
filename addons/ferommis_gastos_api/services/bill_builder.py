"""Factura de proveedor de una comprobación con CFDI. Secciones 5.3, 5.3.1 y 5.6 de CLAUDE.md.

Odoo reproduce lo que DataPixel ya armó en su pantalla "Factura como en Odoo"
(5.3.2): proveedor, líneas con producto y cuenta, impuestos e importes. Aquí solo
se valida (aritmética, receptor, UUID) y se crea; nada se corrige en silencio.

Quedan dos puntos BLOQUEADOS que NO deben implementarse a criterio propio: el
tratamiento del IVA en no deducibles y la regla de IEPS en combustible (preguntas
4 y 5 de la sección 15). Mientras tanto se conservan los impuestos con advertencia.
"""

from decimal import Decimal

from odoo import _

from .errors import ApiError
from .schemas import CENTS

PARAM = "ferommis_gastos_api."


class BillBuilder:

    def __init__(self, env, company, batch, warnings):
        self.env = env
        self.company = company
        self.batch = batch
        self.warnings = warnings
        params = env["ir.config_parameter"].sudo()
        self.tolerance = Decimal(str(params.get_param(PARAM + "cent_tolerance", "0.02")))
        self.journal = env["account.journal"].browse(
            int(params.get_param(PARAM + "purchase_journal_id", 0) or 0)
        ).exists()
        self.non_deductible_account = env["account.account"].browse(
            int(params.get_param(PARAM + "non_deductible_account_id", 0) or 0)
        ).exists()
        self.adjustment_account = env["account.account"].browse(
            int(params.get_param(PARAM + "adjustment_account_id", 0) or 0)
        ).exists()
        self.tip_account = env["account.account"].browse(
            int(params.get_param(PARAM + "tip_account_id", 0) or 0)
        ).exists()

    # ------------------------------------------------------------------
    # Validaciones previas (no escriben)
    # ------------------------------------------------------------------
    def validate(self, data):
        ref = data["external_id"]
        if not data["totales"]:
            raise ApiError("VAL_003", _("La comprobación con CFDI debe traer totales"),
                           ref=ref, field="totales")
        if not data["proveedor"]["rfc"]:
            raise ApiError("VAL_003", _("Falta el RFC del proveedor"), ref=ref,
                           field="proveedor.rfc")
        if not data["fecha_factura"]:
            raise ApiError("VAL_003", _("Falta fecha_factura"), ref=ref, field="fecha_factura")
        if not self.journal or self.journal.type != "purchase":
            raise ApiError("VAL_022", _("No está configurado el diario de compras de la "
                                        "integración"), ref=ref, field="journal")
        self._check_receiver(data)
        self._check_uuid(data)
        self._validate_arithmetic(data)

    def declared_total(self, data):
        """Lo que la factura debe sumar: total del CFDI + propina + ajuste (5.6)."""
        return data["totales"]["total"] + data["propina"] + data["ajuste_edc"]

    def _check_receiver(self, data):
        declared = data["rfc_receptor"]
        own = (self.company.vat or "").strip().upper()
        if declared and own and declared != own:
            raise ApiError(
                "VAL_020",
                _("El CFDI está emitido a %(rfc)s y la compañía es %(own)s",
                  rfc=declared, own=own),
                ref=data["external_id"],
                field="rfc_receptor",
            )

    def _check_uuid(self, data):
        """El UUID no puede estar ya en Odoo: ni por la API ni capturado a mano (VAL_032)."""
        uuid = data["uuid_fiscal"]
        duplicate = self.env["account.move"].search(
            [
                ("company_id", "=", self.company.id),
                "|",
                ("ferommis_cfdi_uuid", "=", uuid),
                ("l10n_mx_edi_cfdi_uuid", "=ilike", uuid),
            ],
            limit=1,
        )
        if duplicate:
            raise ApiError(
                "VAL_032",
                _("El UUID %(uuid)s ya está en %(move)s", uuid=uuid,
                  move=duplicate.name or duplicate.id),
                ref=data["external_id"],
                field="uuid_fiscal",
                details=[{"move_id": duplicate.id, "move_name": duplicate.name}],
            )

    def _validate_arithmetic(self, data):
        """5.6: Odoo recalcula y contrasta. DataPixel es la fuente."""
        ref = data["external_id"]
        totals = data["totales"]
        lines = data["lineas"]
        concept = sum((line["importe"] for line in lines if line["tipo"] != "impuesto_local"),
                      Decimal("0"))
        local = sum((line["importe"] for line in lines if line["tipo"] == "impuesto_local"),
                    Decimal("0"))
        transferred = Decimal("0")
        withheld = Decimal("0")
        for line in lines:
            for tax in line["impuestos"]:
                if tax["clave"].startswith("RET_"):
                    withheld += abs(tax["importe"])
                else:
                    transferred += tax["importe"]

        checks = [
            ("lineas.importe", concept, totals["subtotal"] - totals["descuento"]),
            ("totales.imp_hospedaje", local, totals["imp_hospedaje"]),
            ("totales.iva", transferred, totals["iva"] + totals["otros_impuestos"]),
            ("totales.ret_iva", withheld, totals["ret_iva"] + totals["ret_isr"]),
            ("totales.total",
             totals["subtotal"] - totals["descuento"] + transferred - withheld
             + totals["imp_hospedaje"],
             totals["total"]),
        ]
        for field, computed, declared in checks:
            difference = abs(computed - declared)
            if difference > self.tolerance:
                raise ApiError(
                    "VAL_030",
                    _("%(field)s: las líneas dan %(computed)s y lo declarado es %(declared)s",
                      field=field, computed=computed, declared=declared),
                    ref=ref,
                    field=field,
                )
            if difference:
                self.warnings.append({
                    "code": "WRN_010", "ref": ref,
                    "message": _("%(field)s: diferencia de %(diff)s dentro de la tolerancia",
                                 field=field, diff=difference),
                })

    # ------------------------------------------------------------------
    # Creación
    # ------------------------------------------------------------------
    def create(self, data, resolved):
        """Crea y contabiliza la factura. `resolved` lo arma el servicio de comprobaciones."""
        ref = data["external_id"]
        partner = self._resolve_partner(data)
        analytic = resolved["analytic_distribution"]
        line_vals = [self._line_vals(line, data, analytic) for line in resolved["lines"]]
        line_vals += self._extra_lines(data, resolved, analytic)

        vals = {
            "move_type": "in_invoice",
            "journal_id": self.journal.id,
            "company_id": self.company.id,
            "partner_id": partner.id,
            "invoice_date": data["fecha_factura"],
            "date": data["fecha"],
            "ref": data["no_factura"] or ref,
            "narration": data["no_deducible_nota"] or False,
            "invoice_line_ids": [(0, 0, vals) for vals in line_vals],
            "ferommis_external_ref": ref,
            "ferommis_cfdi_uuid": data["uuid_fiscal"],
            "ferommis_batch_id": self.batch.id,
            "ferommis_collaborator_code": self.batch.collaborator_id.codigo,
            "ferommis_payload_hash": data["hash"],
        }
        payment_method = resolved["payment_method"]
        if payment_method:
            # Computado: manda el del proveedor al recalcular. Se escribe junto con el
            # proveedor y se verifica después de contabilizar (V6).
            vals["l10n_mx_edi_payment_method_id"] = payment_method.id

        move = self.env["account.move"].create(vals)
        self._check_line_amounts(move, resolved, ref)
        self._force_tax_amounts(move, resolved, ref)
        self._check_total(move, data)
        move.action_post()
        if payment_method and move.l10n_mx_edi_payment_method_id != payment_method:
            move.l10n_mx_edi_payment_method_id = payment_method
        return move

    def _resolve_partner(self, data):
        rfc = data["proveedor"]["rfc"]
        before = self.env["res.partner"].search_count([("vat", "=ilike", rfc)])
        partner = self.env["res.partner"]._ferommis_find_or_create_supplier(
            rfc, data["proveedor"]["nombre"], self.company
        )
        if not before:
            self.warnings.append({
                "code": "WRN_030", "ref": data["external_id"],
                "message": _("Se dio de alta el proveedor %(rfc)s - %(nombre)s",
                             rfc=rfc, nombre=partner.name),
            })
        return partner

    def _line_vals(self, item, data, analytic):
        line = item["line"]
        quantity = line["cantidad"] or Decimal("1")
        price = line["precio"]
        gross = quantity * price
        # Odoo expresa el descuento en porcentaje; DataPixel lo manda como importe.
        discount = float(line["descuento"] / gross * 100) if gross and line["descuento"] else 0.0
        name = line["descripcion"] or item["product"].name
        if line["tipo"] == "concepto" and data["datos_adicionales"]:
            name = f"{name}\n{data['datos_adicionales']}"
        return {
            "name": name,
            "product_id": item["product"].id,
            "quantity": float(quantity),
            "price_unit": float(price),
            "discount": discount,
            "account_id": item["account"].id,
            "tax_ids": [(6, 0, item["taxes"].ids)],
            "analytic_distribution": analytic,
            # account_fleet: al contabilizar crea el servicio "factura de proveedor" del vehículo.
            "vehicle_id": item["vehicle"].id or False,
        }

    def _extra_lines(self, data, resolved, analytic):
        ref = data["external_id"]
        extra = []
        if data["propina"]:
            account = resolved["tip_account"] or self.tip_account or self.non_deductible_account
            if not account:
                raise ApiError("VAL_022", _("La comprobación trae propina y no hay cuenta de "
                                            "propina ni de no deducibles"),
                               ref=ref, field="propina.cuenta_id")
            extra.append({
                "name": _("Propina"),
                "quantity": 1.0,
                "price_unit": float(data["propina"]),
                "account_id": account.id,
                "tax_ids": [(6, 0, [])],
                "analytic_distribution": analytic,
            })
        if data["ajuste_edc"]:
            if not self.adjustment_account:
                raise ApiError("VAL_022", _("La comprobación trae ajuste_edc y no hay cuenta "
                                            "de ajuste configurada"),
                               ref=ref, field="ajuste_edc")
            extra.append({
                "name": _("Ajuste contra estado de cuenta"),
                "quantity": 1.0,
                "price_unit": float(data["ajuste_edc"]),
                "account_id": self.adjustment_account.id,
                "tax_ids": [(6, 0, [])],
                "analytic_distribution": analytic,
            })
        return extra

    def _check_line_amounts(self, move, resolved, ref):
        """Cada línea de Odoo debe dar el importe que DataPixel declaró para ella."""
        product_lines = move.invoice_line_ids.filtered(lambda l: l.display_type == "product")
        for item, line in zip(resolved["lines"], product_lines):
            declared = item["line"]["importe"]
            computed = Decimal(str(line.price_subtotal)).quantize(CENTS)
            if abs(computed - declared) > self.tolerance:
                raise ApiError(
                    "VAL_030",
                    _("La línea %(n)s da %(computed)s en Odoo y DataPixel declara "
                      "%(declared)s", n=item["line"]["orden"], computed=computed,
                      declared=declared),
                    ref=ref,
                    field=f"lineas[{item['line']['index']}].importe",
                )

    def _force_tax_amounts(self, move, resolved, ref):
        """V5: el impuesto queda con el importe del CFDI, no con el que recalcula Odoo.

        Odoo redondea por línea y el emisor del CFDI a veces trunca o redondea distinto
        (114.66 × 16 % = 18.3456: el CFDI dice 18.34 y Odoo calcula 18.35). Es lo que
        contabilidad corrige hoy a mano en la factura. Se usa la vía estándar de la
        pantalla: editar `tax_totals` por grupo de impuestos, cuyo inverso ajusta la
        línea de impuesto y la cuenta por pagar. Dentro de la tolerancia se fuerza con
        WRN_010; fuera, VAL_030.
        """
        declared = {}
        for item in resolved["lines"]:
            for tax, clave, amount in item["tax_amounts"]:
                # DataPixel manda las retenciones en positivo; en Odoo restan.
                signed = -abs(amount) if clave.startswith("RET_") else amount
                group = tax.tax_group_id.id
                declared[group] = declared.get(group, Decimal("0")) + signed
        if not declared:
            return
        totals = move.tax_totals
        changed = False
        for subtotal in totals.get("subtotals", []):
            for group in subtotal.get("tax_groups", []):
                if group["id"] not in declared:
                    continue
                computed = Decimal(str(group["tax_amount_currency"])).quantize(CENTS)
                wanted = declared[group["id"]].quantize(CENTS)
                difference = abs(computed - wanted)
                if not difference:
                    continue
                if difference > self.tolerance:
                    raise ApiError(
                        "VAL_030",
                        _("El impuesto %(group)s da %(computed)s en Odoo y el CFDI declara "
                          "%(wanted)s", group=group.get("group_name", ""), computed=computed,
                          wanted=wanted),
                        ref=ref,
                        field="lineas.impuestos.importe",
                    )
                group["tax_amount_currency"] = float(wanted)
                changed = True
                self.warnings.append({
                    "code": "WRN_010", "ref": ref,
                    "message": _("%(group)s ajustado de %(computed)s a %(wanted)s, como el CFDI",
                                 group=group.get("group_name", ""), computed=computed,
                                 wanted=wanted),
                })
        if changed:
            move.tax_totals = totals

    def _check_total(self, move, data):
        """Segunda barrera: la factura ya creada contra total + propina + ajuste (5.6).

        Con los impuestos ya forzados al CFDI (V5) debe cuadrar; una diferencia dentro
        de la tolerancia que quede se advierte, fuera de ella se rechaza.
        """
        ref = data["external_id"]
        computed = Decimal(str(move.amount_total)).quantize(CENTS)
        declared = self.declared_total(data)
        difference = abs(computed - declared)
        if difference > self.tolerance:
            raise ApiError(
                "VAL_030",
                _("Odoo calculó %(odoo)s y DataPixel declara %(dp)s. Revisar los impuestos "
                  "de las líneas y su mapeo.", odoo=computed, dp=declared),
                ref=ref,
                field="totales.total",
            )
        if difference:
            self.warnings.append({
                "code": "WRN_010", "ref": ref,
                "message": _("Diferencia de redondeo de %s entre Odoo y DataPixel", difference),
            })
