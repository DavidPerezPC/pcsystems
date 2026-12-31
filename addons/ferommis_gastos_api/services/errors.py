"""Catálogo de errores de la API y la excepción que lo transporta. Sección 9 de CLAUDE.md.

Vive en `services/` y no en `controllers/` para que los servicios no importen la capa
HTTP: `controllers/main.py` importa los servicios, y si éstos importaran de vuelta
`controllers` el paquete quedaría en un import circular y el módulo no cargaría.
"""

# El código manda; el mensaje es informativo y puede cambiar sin romper al cliente.
ERRORS = {
    "AUTH_001": (401, "API key ausente o desconocida"),
    "AUTH_002": (401, "Cliente inactivo"),
    "AUTH_003": (401, "Firma inválida"),
    "AUTH_004": (401, "Marca de tiempo fuera de ventana"),
    "AUTH_005": (403, "IP no autorizada"),
    "RATE_001": (429, "Límite de peticiones excedido"),
    "VAL_001": (400, "JSON malformado"),
    "VAL_002": (413, "El payload excede el tamaño máximo"),
    "VAL_003": (422, "Campo requerido ausente"),
    "VAL_004": (422, "Tipo o formato inválido"),
    "VAL_020": (422, "El RFC receptor no corresponde a la compañía"),
    "VAL_021": (422, "Colaborador sin mapeo o cuenta analítica inexistente"),
    "VAL_022": (422, "Cuenta contable, producto o diario no resuelve, o la clave no corresponde al ID"),
    "VAL_023": (422, "Clave de impuesto sin mapeo en Odoo"),
    "VAL_024": (422, "Forma de pago SAT desconocida"),
    "VAL_030": (422, "Los importes no cuadran con las líneas e impuestos"),
    "VAL_031": (422, "La comprobación excede el pendiente del lote"),
    "VAL_032": (409, "UUID fiscal ya registrado"),
    "VAL_040": (422, "Comprobante inconsistente con lo declarado"),
    "VAL_041": (422, "El XML no corresponde al UUID o al RFC declarados"),
    "VAL_042": (422, "Más de 3 comprobantes en una comprobación"),
    "NOT_FOUND": (404, "El recurso solicitado no existe"),
    "BIZ_010": (409, "Comprobación ya aplicada con otros datos"),
    "BIZ_011": (409, "El lote ya existe con otros datos"),
    "BIZ_012": (409, "Lote cerrado o cancelado: no admite comprobaciones"),
    "BIZ_013": (409, "La comprobación ya pertenece a otro lote"),
    "BIZ_014": (409, "Lote ocupado por otra comprobación; reintentar"),
    "SRV_001": (500, "Error interno"),
    "SRV_002": (501, "Funcionalidad aún no disponible"),
}


class ApiError(Exception):
    """Error de negocio que la capa de API traduce a una respuesta con código."""

    def __init__(self, code, message=None, ref=None, field=None, details=None):
        self.code = code
        self.message = message or ERRORS.get(code, (500, "Error"))[1]
        self.ref = ref
        self.field = field
        self.details = details or []
        super().__init__(self.message)

    @property
    def status(self):
        """Código HTTP asociado al código de error."""
        return ERRORS.get(self.code, (500, ""))[0]
