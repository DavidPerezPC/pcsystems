"""Agregar una comprobación a un lote. Secciones 5.1.1, 5.3, 5.5, 5.7 y 6.2 de CLAUDE.md.

Cada comprobación es atómica: si algo falla, el decorador de la ruta hace rollback
de toda la petición y el lote queda como estaba.
"""

from decimal import Decimal

from odoo import _
from odoo.exceptions import LockError

from .attachment_store import AttachmentStore
from .bill_builder import BillBuilder
from .errors import ApiError
from .lot_service import LotService, money
from .reconciler import Reconciler
from .references import ReferenceResolver
from .schemas import validate_voucher
from .tax_resolver import TaxResolver

# Precedencia del código cuando hay varios problemas de catálogo juntos.
PROBLEM_PRECEDENCE = ("VAL_003", "VAL_004", "VAL_021", "VAL_022", "VAL_023")


class VoucherService:

    def __init__(self, env, client):
        self.env = env
        self.client = client
        self.company = client.company_id
        self.warnings = []
        self.lots = LotService(env, client)

    # ------------------------------------------------------------------
    def add(self, lot_ref, payload):
        """`POST /lotes/{lote}/comprobaciones`. Devuelve (data, warnings, status)."""
        data = validate_voucher(payload)
        ref = data["external_id"]

        batch = self.lots.find(lot_ref)
        if not batch:
            raise ApiError("NOT_FOUND", _("No existe el lote %s", lot_ref), ref=lot_ref,
                           field="lote")
        self._lock(batch, ref)

        existing = self._existing(ref)
        if existing:
            return self._replay(batch, existing, data)

        if batch.state in ("cerrado", "cancelado"):
            raise ApiError("BIZ_012", _("El lote %(lote)s está %(estado)s",
                                        lote=batch.external_id, estado=batch.state),
                           ref=ref)
        if batch.state == "en_deudor":
            raise ApiError("SRV_002", _("La liquidación contra Funcionarios y Empleados se "
                                        "entrega en la fase 6."), ref=ref)

        resolved = self._resolve(batch, data)
        kind = self._kind(data, resolved)
        apply = {
            "factura": self._apply_invoice,
            "no_deducible": self._apply_non_deductible,
            "deposito": self._apply_deposit,
        }[kind]
        voucher = apply(batch, data, resolved)
        self._update_state(batch)
        return self.serialize(batch, voucher), self.warnings, 201

    # ------------------------------------------------------------------
    # Tipos de comprobación
    # ------------------------------------------------------------------
    def _apply_invoice(self, batch, data, resolved):
        """Factura de proveedor conciliada contra la línea del lote (5.3)."""
        ref = data["external_id"]
        builder = BillBuilder(self.env, self.company, batch, self.warnings)
        builder.validate(data)
        attachments = AttachmentStore(self.env, self.company, self.warnings)
        prepared = attachments.prepare(data, require_xml=True)
        self._check_pending(batch, builder.declared_total(data), ref)

        move = builder.create(data, resolved)
        # Dentro de la tolerancia el total de Odoo puede quedar centavos arriba del
        # declarado: nunca se concilia por más del pendiente (haría un parcial, V12).
        self._check_pending(batch, Decimal(str(move.amount_total)), ref)
        xml = attachments.store(move, prepared, ref)
        attachments.register_cfdi(move, xml)
        Reconciler(self.env, batch).apply_invoice(move)
        return self._register(batch, data, "factura", move.amount_total, move=move)

    def _apply_non_deductible(self, batch, data, resolved):
        """Un apunte por línea en el asiento de la línea del lote, sin factura (5.4, V9)."""
        ref = data["external_id"]
        for item in resolved["lines"]:
            line = item["line"]
            if line["tipo"] != "concepto" or line["impuestos"]:
                raise ApiError("VAL_004", _("Línea %s: el no deducible no lleva impuestos ni "
                                            "líneas de impuesto local", line["orden"]),
                               ref=ref, field=f"lineas[{line['index']}]")
        total = sum((item["line"]["importe"] for item in resolved["lines"]), Decimal("0"))
        self._check_header_amount(data, total)
        attachments = AttachmentStore(self.env, self.company, self.warnings)
        prepared = attachments.prepare(data)
        self._check_pending(batch, total, ref)

        voucher = self._register(batch, data, "no_deducible", total,
                                 move=batch.statement_line_id.move_id)
        reconciler = Reconciler(self.env, batch)
        partner = batch.collaborator_id.partner_id
        for item in resolved["lines"]:
            line = item["line"]
            label = line["descripcion"] or data["concepto"] or item["product"].display_name
            if data["datos_adicionales"]:
                label = f"{label}\n{data['datos_adicionales']}"
            reconciler.add_line({
                "account_id": item["account"].id,
                "balance": float(line["importe"]),
                "name": label,
                "partner_id": partner.id,
                "product_id": item["product"].id,
                "analytic_distribution": resolved["analytic_distribution"] or False,
                "ferommis_external_ref": ref,
                "ferommis_voucher_id": voucher.id,
            }, ref)
        self._check_applied(batch, voucher, ref)
        attachments.store(batch.statement_line_id.move_id, prepared, ref)
        return voucher

    def _apply_deposit(self, batch, data, resolved):
        """Depósito del sobrante: línea de extracto +importe contra 107.01.001 (5.4.1)."""
        ref = data["external_id"]
        amount = resolved["lines"][0]["line"]["importe"]
        self._check_header_amount(data, amount)
        debtor_account = self._debtor_account(ref)
        journal = self._deposit_journal(batch, data)
        attachments = AttachmentStore(self.env, self.company, self.warnings)
        prepared = attachments.prepare(data)
        self._check_pending(batch, amount, ref)

        collaborator = batch.collaborator_id.partner_id
        payment_ref = _("RETORNO DE EFECTIVO %(name)s %(date)s",
                        name=(collaborator.name or "").upper(),
                        date=data["fecha"].strftime("%d/%m/%Y"))
        if data["referencia"]:
            payment_ref = f"{payment_ref} {data['referencia']}"

        reconciler = Reconciler(self.env, batch)
        deposit, deposit_line = reconciler.create_deposit(
            journal, data["fecha"], amount, payment_ref, debtor_account, ref
        )
        voucher = self._register(batch, data, "deposito", amount, move=deposit.move_id,
                                 statement_line=deposit)
        lot_line = reconciler.add_line({
            "account_id": debtor_account.id,
            "balance": float(amount),
            "name": payment_ref,
            "partner_id": collaborator.id,
            "ferommis_external_ref": ref,
            "ferommis_voucher_id": voucher.id,
        }, ref)
        deposit_line.write({"ferommis_voucher_id": voucher.id})
        (lot_line | deposit_line).reconcile()
        if not (lot_line.reconciled and deposit_line.reconciled):
            raise ApiError("SRV_001", _("No se pudo conciliar el depósito contra el lote"),
                           ref=ref)
        self._check_applied(batch, voucher, ref)
        attachments.store(deposit.move_id, prepared, ref)
        return voucher

    # ------------------------------------------------------------------
    # Pasos
    # ------------------------------------------------------------------
    def _lock(self, batch, ref):
        """Dos comprobaciones simultáneas del mismo lote no pueden leer el mismo pendiente."""
        try:
            batch.lock_for_update()
        except LockError:
            raise ApiError("BIZ_014", _("El lote %s está ocupado por otra comprobación; "
                                        "reintentar", batch.external_id), ref=ref)

    def _existing(self, ref):
        return self.env["ferommis.gastos.voucher"].search(
            [("external_id", "=", ref), ("company_id", "=", self.company.id)], limit=1
        )

    def _replay(self, batch, voucher, data):
        """Idempotencia de negocio (5.7)."""
        ref = data["external_id"]
        if voucher.batch_id != batch:
            raise ApiError(
                "BIZ_013",
                _("La comprobación %(ref)s ya pertenece al lote %(lote)s",
                  ref=ref, lote=voucher.batch_id.external_id or "-"),
                ref=ref,
            )
        if voucher.payload_hash != data["hash"]:
            raise ApiError(
                "BIZ_010",
                _("La comprobación %(ref)s ya está aplicada en %(move)s con otros datos. "
                  "Para corregirla, revertirla y enviarla de nuevo.",
                  ref=ref, move=voucher.move_id.name or "-"),
                ref=ref,
            )
        return self.serialize(batch, voucher), self.warnings, 200

    def _register(self, batch, data, kind, amount, move, statement_line=None):
        """Registro de control de la comprobación: huella y lo que creó (5.7)."""
        return self.env["ferommis.gastos.voucher"].create({
            "external_id": data["external_id"],
            "company_id": self.company.id,
            "batch_id": batch.id,
            "kind": kind,
            "amount": float(amount),
            "date": data["fecha"],
            "payload_hash": data["hash"],
            "move_id": move.id,
            "statement_line_id": statement_line.id if statement_line else False,
        })

    def _check_header_amount(self, data, total):
        if data["importe"] is not None and data["importe"] != total:
            raise ApiError(
                "VAL_030",
                _("importe %(header)s no es la suma de las líneas, %(total)s",
                  header=data["importe"], total=total),
                ref=data["external_id"], field="importe",
            )

    def _check_applied(self, batch, voucher, ref):
        """El pendiente debe haber bajado exactamente en el importe de la comprobación."""
        before = batch.amount - sum(
            (batch.voucher_ids - voucher).mapped("amount")
        )
        if not batch.currency_id.is_zero(batch._pending_amount() - (before - voucher.amount)):
            raise ApiError("SRV_001", _("El pendiente del lote no bajó en el importe de la "
                                        "comprobación"), ref=ref)

    def _debtor_account(self, ref):
        # sudo: leer un parámetro de sistema; el usuario técnico no es administrador.
        account_id = int(self.env["ir.config_parameter"].sudo().get_param(
            "ferommis_gastos_api.debtor_account_id", 0) or 0)
        account = self.env["account.account"].browse(account_id).exists()
        if not account or not account.reconcile:
            raise ApiError("VAL_022", _("Falta configurar la cuenta de funcionarios y "
                                        "empleados (conciliable) en los ajustes del módulo"),
                           ref=ref)
        return account

    def _deposit_journal(self, batch, data):
        if not data["journal_id"]:
            return batch.journal_id
        resolver = ReferenceResolver(self.env, self.company)
        journal = resolver.resolve(
            "account.journal", data["journal_id"], data["journal_code"], tipo="diario",
            code_of=lambda j: j.code, domain=[("company_id", "=", self.company.id)],
            check=LotService._journal_problem,
        )
        if resolver.problems:
            raise ApiError("VAL_022", _("El diario del depósito no se resolvió. Ver el "
                                        "detalle."), ref=data["external_id"],
                           details=resolver.problems)
        return journal

    def _resolve(self, batch, data):
        """Catálogos por ID + clave (5.1.2), impuestos por clave + tasa, y la cuenta de cada
        línea. Junta todos los problemas y los reporta de una vez.
        """
        resolver = ReferenceResolver(self.env, self.company)
        problems = resolver.problems
        Template = self.env["product.template"]
        non_deductible = Template._ferommis_non_deductible_account()
        company_domain = [("company_id", "in", [self.company.id, False])]

        analytic = self.env["account.analytic.account"]
        if data["analitica_id"]:
            analytic = resolver.resolve(
                "account.analytic.account", data["analitica_id"], data["analitica_codigo"],
                tipo="analitica", code_of=lambda a: a.code, domain=company_domain,
                unknown_code="VAL_021",
            )
        elif batch.collaborator_id.analytic_account_id:
            analytic = batch.collaborator_id.analytic_account_id

        taxes = TaxResolver(self.env, self.company)
        lines = []
        for line in data["lineas"]:
            product = resolver.resolve(
                "product.product", line["producto_id"], line["producto_codigo"],
                tipo="producto", code_of=lambda p: p.product_tmpl_id.ferommis_codigo,
                domain=company_domain + [("product_tmpl_id.ferommis_published", "=", True)],
            )
            behavior = product.product_tmpl_id.ferommis_behavior if product else False
            account = self.env["account.account"]
            if line["cuenta_id"]:
                account = resolver.resolve(
                    "account.account", line["cuenta_id"], line["cuenta_codigo"],
                    tipo="cuenta", code_of=lambda a: a.code,
                    domain=[("company_ids", "in", self.company.id)],
                )
            elif behavior != "retorno":
                problems.append({
                    "tipo": "cuenta", "linea": line["orden"], "code": "VAL_003",
                    "motivo": _("Faltan cuenta_id y cuenta_codigo"),
                })

            if product and account and behavior == "no_deducible" and account != non_deductible:
                problems.append({
                    "tipo": "cuenta", "linea": line["orden"], "id": account.id,
                    "codigo": account.code, "code": "VAL_022",
                    "motivo": _("Un producto no deducible va a la cuenta de no deducibles %s",
                                non_deductible.code or "-"),
                })
            elif product and account and behavior == "gasto":
                expected = product.product_tmpl_id._ferommis_expense_account()
                if expected and account != expected:
                    self.warnings.append({
                        "code": "WRN_080", "ref": data["external_id"],
                        "message": _("Línea %(n)s: se usa la cuenta %(sent)s enviada por "
                                     "DataPixel; el producto %(product)s tiene %(own)s",
                                     n=line["orden"], sent=account.code,
                                     product=product.display_name, own=expected.code),
                    })

            vehicle = self.env["fleet.vehicle"]
            if line["vehiculo_id"]:
                # Clave = nombre del vehículo en Odoo: varios no tienen placa (5.1.2).
                vehicle = resolver.resolve(
                    "fleet.vehicle", line["vehiculo_id"], line["vehiculo_codigo"],
                    tipo="vehiculo", code_of=lambda v: v.name, domain=company_domain,
                )

            line_taxes = self.env["account.tax"]
            tax_amounts = []
            if line["tipo"] == "concepto":
                for tax in line["impuestos"]:
                    try:
                        record = taxes.resolve(tax["clave"], tax["tasa"],
                                               ref=data["external_id"])
                        line_taxes |= record
                        tax_amounts.append((record, tax["clave"], tax["importe"]))
                    except ApiError as error:
                        problems.append({"tipo": "impuesto", "linea": line["orden"],
                                         "clave": tax["clave"], "tasa": str(tax["tasa"]),
                                         "code": error.code, "motivo": error.message})
            lines.append({"line": line, "product": product, "behavior": behavior,
                          "account": account, "taxes": line_taxes, "vehicle": vehicle,
                          "tax_amounts": tax_amounts})

        tip_account = self.env["account.account"]
        if data["propina_cuenta_id"]:
            tip_account = resolver.resolve(
                "account.account", data["propina_cuenta_id"], data["propina_cuenta_codigo"],
                tipo="cuenta_propina", code_of=lambda a: a.code,
                domain=[("company_ids", "in", self.company.id)],
            )

        payment_method = self.env["l10n_mx_edi.payment.method"]
        if data["forma_pago_cfdi"]:
            payment_method = payment_method.search(
                [("code", "=", data["forma_pago_cfdi"])], limit=1
            )
            if not payment_method:
                problems.append({"tipo": "forma_pago_cfdi", "codigo": data["forma_pago_cfdi"],
                                 "code": "VAL_024"})

        if problems:
            codes = {p["code"] for p in problems}
            code = next((c for c in PROBLEM_PRECEDENCE if c in codes), sorted(codes)[0])
            raise ApiError(
                code,
                _("No se resolvieron %s referencias de la comprobación. Ver el detalle.",
                  len(problems)),
                ref=data["external_id"],
                details=problems,
            )
        return {
            "analytic_distribution": {str(analytic.id): 100.0} if analytic else False,
            "lines": lines,
            "tip_account": tip_account,
            "payment_method": payment_method,
        }

    def _kind(self, data, resolved):
        """El tipo de comprobación lo deciden `uuid_fiscal` y los productos (5.1.1)."""
        ref = data["external_id"]
        behaviors = [item["behavior"] for item in resolved["lines"]]
        if "retorno" in behaviors and (data["uuid_fiscal"] or len(behaviors) > 1):
            raise ApiError("VAL_004", _("El producto de retorno va solo, en una comprobación "
                                        "sin CFDI"), ref=ref, field="lineas")
        if data["uuid_fiscal"]:
            if not any(item["line"]["tipo"] == "concepto" for item in resolved["lines"]):
                raise ApiError("VAL_003", _("La factura necesita al menos una línea de "
                                            "concepto"), ref=ref, field="lineas")
            if "no_deducible" in behaviors:
                # BLOQUEADO - pregunta 4: el IVA del no deducible se conserva y se avisa.
                self.warnings.append({
                    "code": "WRN_050", "ref": ref,
                    "message": _("Factura con líneas no deducibles: el tratamiento del IVA "
                                 "está pendiente de definir con contabilidad"),
                })
            return "factura"
        if behaviors == ["retorno"]:
            return "deposito"
        if behaviors and all(b == "no_deducible" for b in behaviors):
            return "no_deducible"
        raise ApiError("VAL_003", _("Falta uuid_fiscal: la comprobación trae productos de "
                                    "gasto"), ref=ref, field="uuid_fiscal")

    def _check_pending(self, batch, amount, ref):
        pending = Decimal(str(batch._pending_amount())).quantize(Decimal("0.01"))
        if amount > pending:
            raise ApiError(
                "VAL_031",
                _("La comprobación suma %(amount)s y el pendiente del lote es %(pending)s",
                  amount=amount, pending=pending),
                ref=ref,
                details=[{"importe": str(amount), "pendiente": str(pending)}],
            )

    def _update_state(self, batch):
        if batch.state == "abierto" and batch.currency_id.is_zero(batch._pending_amount()):
            batch.state = "conciliado"

    # ------------------------------------------------------------------
    def serialize(self, batch, voucher):
        move = voucher.move_id
        result = {
            "comprobacion": voucher.external_id,
            "comportamiento": voucher.kind,
            "aplicacion": "linea",
            "move_id": move.id,
            "move_name": move.name,
            "importe": money(voucher.amount),
            "lote": {
                "lote": batch.external_id,
                "estado": batch.state,
                "importe": money(batch.amount),
                "comprobado": money(batch.amount - batch._pending_amount()),
                "pendiente": money(batch._pending_amount()),
            },
        }
        if voucher.kind == "no_deducible":
            result["move_line_ids"] = voucher.move_line_ids.ids
        if voucher.kind == "deposito":
            result["statement_line_id"] = voucher.statement_line_id.id
        return result
