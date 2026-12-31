# ferommis_gastos_api

Integración de gastos entre **DataPixel** y **Odoo 19** para FEROMMIS.

Cuando DataPixel cierra la comprobación de un periodo, empuja el paquete completo a
Odoo: los movimientos del estado de cuenta, las facturas de proveedor con su desglose
contable y analítico, los comprobantes fiscales y la relación entre cada cargo y los
gastos que lo cubren. Odoo lo reproduce; no decide.

**La especificación completa está en [`CLAUDE.md`](CLAUDE.md).** Este README sólo cubre
cómo poner el módulo a funcionar.

---

## Estado de la implementación

La especificación vigente es la **v3.7** (31/12/2026): lotes que se abren como línea de extracto,
comprobaciones que se envían una por una y cuyas líneas son productos de Odoo con `can_be_expensed`, publicados en
`GET /catalogos`. Toda referencia a un catálogo viaja como par ID de Odoo + clave. Las fases 3 (lotes, catálogo de productos), 4 (comprobación con CFDI) y 5 (no deducible y depósito de sobrante) están entregadas; en Ajustes hay que configurar además la cuenta de funcionarios y empleados (107.01.001) para los depósitos; qué se conserva y qué cambia está en la sección 17 de [`CLAUDE.md`](CLAUDE.md).

---

## Instalación

```bash
# Desde el directorio de addons
odoo -d ferommis_dev -i ferommis_gastos_api --stop-after-init
```

Depende de `base`, `mail`, `account`, `analytic` y `l10n_mx`.

## Configuración mínima

1. **Contabilidad → Ajustes → Integración de gastos FEROMMIS**: diario de compras,
   cuenta de no deducibles (601.83.001), cuenta de ajuste de centavos, tolerancia.
2. **Gastos FEROMMIS → Configuración → Colaboradores**: un renglón por colaborador de
   DataPixel con su contacto y su cuenta analítica. Odoo asigna la clave (`COL-0001`…);
   DataPixel recibe el par ID + clave en `GET /catalogos` y lo manda al abrir cada lote.
3. **→ Tipos de gasto**: la clave de DataPixel contra el producto y la cuenta de Odoo.
   Para Hotel, además la cuenta de ISH (602.49.012).
4. **→ Impuestos**: cada clave (`IVA16`, `IVA8`, `IVA0`, `EXENTO`, `RET_IVA`,
   `RET_ISR`, `IEPS`) con su tasa y su impuesto de compra. `ISH` no lleva impuesto:
   se registra como línea.
5. **→ Clientes de la API**: cree el cliente DataPixel con un usuario técnico y pulse
   **Generar credenciales**. La API key y el secreto se muestran una sola vez.

### El usuario técnico

Debe pertenecer al grupo *Integración de gastos (API)* y **no** tener acceso al
backend. Crearlo a mano, no por datos del módulo: así queda claro quién lo creó y con
qué permisos.

---

## Probar la conexión

```bash
TS=$(date +%s)
BODY=''
SIG=$(printf "%s.%s" "$TS" "$BODY" | openssl dgst -sha256 -hmac "$SECRET" | awk '{print $2}')

curl -s https://odoo.ejemplo.mx/api/v1/ferommis/salud \
  -H "X-API-Key: $API_KEY" \
  -H "X-Timestamp: $TS" \
  -H "X-Signature: $SIG"
```

Respuesta esperada:

```json
{"success": true, "data": {"status": "ok", "modulo": "ferommis_gastos_api", ...},
 "error": null, "warnings": [], "request_id": "..."}
```

---

## Tests

```bash
odoo -d ferommis_test -u ferommis_gastos_api --test-enable --stop-after-init --log-level=test
odoo -d ferommis_test -u ferommis_gastos_api --test-tags /ferommis_gastos_api:TestAuth
```

---

## Notas de implementación

**Los importes viajan como cadena, no como número.** DataPixel usa `DECIMAL(12,2)`;
convertirlos a float en el camino reintroduce los centavos que se quieren evitar.
`services/schemas.py` rechaza explícitamente un float y lo traduce a `Decimal`.

**El secreto HMAC se guarda en claro.** No puede ser de otro modo: validar una firma
exige recalcularla, y eso requiere el secreto original. El campo está restringido al
grupo de administración de sistemas y nunca se expone por la API ni por la bitácora.
Si hace falta cifrado en reposo, va a nivel de base de datos o de disco.

**La idempotencia tiene dos niveles.** La clave `X-Idempotency-Key` protege contra
reenvíos de transporte; las restricciones únicas sobre `ferommis_external_ref` y
`ferommis_cfdi_uuid` protegen contra todo lo demás. El segundo nivel es el que de
verdad impide duplicar un asiento.

**No hay motor de conciliación y no debe haberlo.** DataPixel resuelve el
emparejamiento en origen. Si en algún momento parece que falta lógica de matching, es
señal de que el contrato cambió y hay que revisarlo con ellos.

---

PC Systems IT Advisory · contacto@pcsystems.mx · odoo.pcsystems.mx
