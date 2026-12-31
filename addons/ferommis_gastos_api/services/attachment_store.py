"""Comprobantes de una comprobación: XML, PDF, fotos. Secciones 5.3 y 8.3–8.4 de CLAUDE.md.

Se hace en dos pasos para respetar la atomicidad: `prepare` decodifica y verifica
todo ANTES de crear la factura (un comprobante malo rechaza la comprobación sin
escribir nada), y `store` adjunta lo ya verificado.

El XML viene de un tercero: se parsea con las defensas de lxml activadas y solo
para verificar que coincide con lo declarado en el JSON.
"""

import base64
import binascii

from lxml import etree

from odoo import _, fields

from .errors import ApiError

# Espacios de nombres del CFDI 4.0.
NS = {
    "cfdi": "http://www.sat.gob.mx/cfd/4",
    "tfd": "http://www.sat.gob.mx/TimbreFiscalDigital",
}


class AttachmentStore:

    def __init__(self, env, company, warnings):
        self.env = env
        self.company = company
        self.warnings = warnings
        self.max_bytes = (
            int(
                env["ir.config_parameter"]
                .sudo()
                .get_param("ferommis_gastos_api.max_attachment_mb", "10")
            )
            * 1024
            * 1024
        )

    # ------------------------------------------------------------------
    def prepare(self, data, require_xml=False):
        """Decodifica y verifica los comprobantes. Devuelve [(item, bytes)].

        No escribe nada. `require_xml`: la comprobación con CFDI exige su XML.
        """
        ref = data["external_id"]
        prepared = []
        for item in data["comprobantes"]:
            if not isinstance(item, dict):
                raise ApiError("VAL_004", _("Cada comprobante debe ser un objeto"), ref=ref,
                               field="comprobantes")
            content = self._decode(item, ref)
            if item.get("tipo") == "xml":
                self._verify_cfdi(content, data, ref)
            prepared.append((item, content))

        if require_xml and not any(item.get("tipo") == "xml" for item, _c in prepared):
            raise ApiError("VAL_003", _("La comprobación con CFDI debe traer su XML"),
                           ref=ref, field="comprobantes")
        if not prepared:
            self.warnings.append({
                "code": "WRN_040", "ref": ref,
                "message": _("La comprobación no trae comprobantes"),
            })
        return prepared

    def store(self, record, prepared, ref):
        """Adjunta los comprobantes al registro. Devuelve el adjunto del XML (o vacío)."""
        xml_attachment = self.env["ir.attachment"]
        for item, content in prepared:
            attachment = self.env["ir.attachment"].create(
                {
                    "name": item.get("nombre_original") or f"{ref}.{item.get('tipo')}",
                    "raw": content,
                    "mimetype": item.get("mime") or "application/octet-stream",
                    "res_model": record._name,
                    "res_id": record.id,
                }
            )
            if item.get("tipo") == "xml" and not xml_attachment:
                xml_attachment = attachment
        return xml_attachment

    def register_cfdi(self, move, xml_attachment):
        """Registra el XML como CFDI recibido, igual que el importador de l10n_mx_edi (V14).

        Con esto la factura toma su folio fiscal (`l10n_mx_edi_cfdi_uuid`) y entra a la
        revisión de estado SAT estándar de las facturas de proveedor.
        """
        if not xml_attachment:
            return
        self.env["l10n_mx_edi.document"].create(
            {
                "move_id": move.id,
                "invoice_ids": [(6, 0, move.ids)],
                "state": "invoice_received",
                "sat_state": "not_defined",
                "attachment_id": xml_attachment.id,
                "datetime": fields.Datetime.now(),
            }
        )

    # ------------------------------------------------------------------
    def _decode(self, item, ref):
        raw = item.get("contenido_base64")
        if not raw:
            raise ApiError("VAL_003", _("El comprobante viene sin contenido"), ref=ref,
                           field="comprobantes.contenido_base64")
        try:
            content = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise ApiError("VAL_040", _("El comprobante no es base64 válido"), ref=ref,
                           field="comprobantes.contenido_base64")

        declared = item.get("tamano_bytes")
        if declared not in (None, ""):
            try:
                declared = int(declared)
            except (TypeError, ValueError):
                raise ApiError("VAL_004", _("tamano_bytes debe ser entero"), ref=ref,
                               field="comprobantes.tamano_bytes")
            if declared != len(content):
                raise ApiError(
                    "VAL_040",
                    _("El comprobante declara %(dec)s bytes y trae %(real)s",
                      dec=declared, real=len(content)),
                    ref=ref,
                    field="comprobantes.tamano_bytes",
                )
        if len(content) > self.max_bytes:
            raise ApiError(
                "VAL_002",
                _("El comprobante excede el tamaño máximo permitido"),
                ref=ref,
                field="comprobantes.contenido_base64",
            )
        return content

    def _verify_cfdi(self, content, data, ref):
        """Comprueba que el XML corresponde al UUID y al RFC declarados (VAL_041).

        No se valida el CFDI contra el SAT: eso está fuera de alcance (sección 16).
        """
        parser = etree.XMLParser(
            resolve_entities=False, no_network=True, huge_tree=False, recover=False
        )
        try:
            root = etree.fromstring(content, parser=parser)
        except etree.XMLSyntaxError as error:
            raise ApiError("VAL_041", _("El XML no se pudo leer: %s", error), ref=ref,
                           field="comprobantes")

        timbre = root.find(".//tfd:TimbreFiscalDigital", namespaces=NS)
        uuid_xml = (timbre.get("UUID") if timbre is not None else "") or ""
        emisor = root.find("cfdi:Emisor", namespaces=NS)
        rfc_xml = (emisor.get("Rfc") if emisor is not None else "") or ""

        if data["uuid_fiscal"] and uuid_xml.upper() != data["uuid_fiscal"]:
            raise ApiError("VAL_041", _("El UUID del XML no coincide con el declarado"),
                           ref=ref, field="uuid_fiscal")
        rfc = data["proveedor"]["rfc"]
        if rfc and rfc_xml.upper() != rfc:
            raise ApiError("VAL_041", _("El RFC emisor del XML no coincide con el declarado"),
                           ref=ref, field="proveedor.rfc")
