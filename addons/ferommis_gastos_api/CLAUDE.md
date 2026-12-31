# ferommis_gastos_api — Especificación de desarrollo

> Módulo propietario **Odoo 19** para FEROMMIS.
> Recibe, desde el sistema de gastos de **DataPixel**, las comprobaciones de gastos de los
> colaboradores **una por una**, agrupadas en un **lote de comprobación** (el reembolso o pago al
> colaborador). El lote vive en Odoo como una línea de extracto bancario; cada comprobación crea su
> factura de proveedor con sus comprobantes y se concilia contra esa línea, hasta dejarla saldada.
>
> Referencia comercial: propuesta **PCS-2026-FRM-001** (PC Systems IT Advisory).
> Fuente de datos: *Estructura de datos de Ferommis para la integración con Odoo 19*,
> DataPixel v1.0, 14/12/2026 — L.I. Rafael Contreras Inzunza.
> Autor técnico: David Pérez — PC Systems IT Advisory.

**Versión de esta spec: 3.8** (31/12/2026; fase 5 entregada, sección 17). La 3.8 hace del
**colaborador** una referencia más por par (`colaborador_id` + `colaborador_codigo`, 5.1.2): la clave
la asigna Odoo (secuencia `COL-0001`…) y DataPixel la recibe en `GET /catalogos` y guarda la relación
con su propio colaborador. La 3.7 resuelve la
**gasolina** (5.3.3): la factura se parte en base gravada y parte no objeto (clave `NO_OBJETO`), las dos
con el mismo producto, y cada línea puede llevar un **vehículo de la flotilla de Odoo** (par
`vehiculo_id` + `vehiculo_codigo`). La 3.6 parte de la pantalla
de captura de DataPixel ("Factura como en Odoo", 5.3.2): la **cuenta la decide DataPixel** y viaja
obligatoria en cada línea (si difiere de la del producto, `WRN_080`), los **datos adicionales** de cada
tipo de gasto van en la etiqueta de las líneas (5.3.1), y el XML se registra como CFDI recibido de
Odoo. La 3.5
hace que **toda referencia a un catálogo viaje como par ID de Odoo + clave**, los dos obligatorios
(5.1.2): el ID decide, la clave confirma. La 3.4 fija que el catálogo son los productos con
`can_be_expensed` y que los no deducibles comparten una cuenta que viene en la comprobación. La 3.3 hizo de los **productos de Odoo** el catálogo de
la comprobación: cada línea trae un producto con `can_be_expensed`, que será la línea de la factura, y DataPixel
lo toma de `GET /catalogos` (5.1, 6.7). Desaparece `ferommis.expense.type.map`. La 3.2 definió el tipo de comprobación por producto
(factura, no deducible, depósito de sobrante), agrega el depósito (5.4.1) y deja el corte solo en
manos de DataPixel. La 3.1 agregó el corte de mes contra Funcionarios y Empleados (5.8). La 3.0 cambió el modelo de procesamiento: ya no se recibe un
lote cerrado completo en una sola petición, sino un lote que se abre y al que se le van agregando
comprobaciones de una en una (sección 1.2). La v2.1 queda como antecedente; lo que sigue vigente de
ella (autenticación, idempotencia, armado de facturas, verificaciones V1–V8) se conserva aquí.
El estado del código contra esta versión está en la sección 17.

---

## 0. Cómo usar este archivo

Fuente de verdad del módulo. Antes de escribir código:

1. Lee la sección 2 y **ejecuta las verificaciones de la sección 14** contra el código fuente de la
   instalación de Odoo 19. No asumas firmas de métodos de versiones anteriores.
2. Implementa en el orden de la sección 13. No adelantes fases.
3. Cada fase cierra con sus tests en verde:
   `odoo -d <base> -u ferommis_gastos_api --test-tags /ferommis_gastos_api --stop-after-init`.
   Base de trabajo: copia de `ferommis261120` (nunca la base original; ver sección 12).
4. Si la spec choca con el comportamiento real de Odoo 19, **para y reporta**. Las secciones 5 y 6
   son contrato con un tercero (DataPixel): cambiarlas tiene costo externo y requiere acuerdo.

**Reglas duras**

- Odoo **reproduce**, no decide. Qué comprobación pertenece a qué lote lo dice DataPixel. Este
  módulo no implementa motor de conciliación ni heurísticas de matching.
- Los importes y los impuestos **llegan calculados**. Odoo los recalcula solo para validar; si
  difieren más allá de la tolerancia, se rechaza la comprobación. Nunca se "corrige" en silencio.
- **Cada comprobación es atómica**: factura, adjuntos y conciliación contra el lote entran juntos o no
  entra nada. Una comprobación rechazada no afecta a las ya aplicadas en el mismo lote.
- Todo endpoint es idempotente. Un reenvío **nunca** duplica un asiento.
- No se modifica el comportamiento estándar de Odoo: solo `_inherit`.
- Nada de SQL directo sobre `account_move_line`. Los asientos se crean con el ORM y se
  contabilizan con `action_post()`.
- Ningún `sudo()` sin comentario que justifique el salto de permisos. Todo se aplica con el usuario
  técnico; sus permisos salen del grupo de integración (8.1), no de `sudo()`.
- Ningún secreto en el repositorio ni en datos de demo.
- Español en textos de usuario y mensajes de error; inglés en nombres de variables, modelos y campos.

---

## 1. Contexto

### 1.1 El acuerdo

FEROMMIS tercerizó la administración de gastos de sus colaboradores con **DataPixel**, que opera
su propio sistema (MySQL 8) donde el colaborador captura el gasto, el jefe lo aprueba y la contadora
lo desglosa.

**Cómo se hace hoy en Odoo (a mano).** Analizado en `ferommis261120` sobre 13 reembolsos de
octubre–noviembre 2026 (líneas de extracto 24408, 24409, 24411, 24478–24481, 24613, 24620, 24626,
24630, 24631, 24633), todos capturados por *administracionyfinanzas*:

1. Se capturan las facturas de proveedor del colaborador para la semana (diario `FACTU`), cada una
   con su XML y su PDF adjuntos (siempre 2) y una cuenta analítica al 100 %.
2. Se crea una línea de extracto en el banco `BAJIO` (cuenta 102.01.003) por el total del reembolso:
   `REEMBOLSO <COLABORADOR> <PERIODO>`, importe negativo, contacto = el colaborador.
3. Se concilia esa línea contra la cuenta por pagar (201.01.001) de cada factura. Lo que no tiene
   CFDI se manda como apunte directo de la misma línea a **601.83.001** (no deducibles), con la
   analítica del colaborador. Ejemplo, línea 24631 (−22,265.35, Leopoldo Navarro, 09–15 nov):
   8 facturas por 20,766.10 + 1,499.25 a 601.83.001.

Todo el ciclo de un reembolso se captura en minutos, primero las facturas y al final la línea y su
conciliación.

**Reembolsos que cruzan fin de mes (práctica actual).** Si al cierre del mes no han llegado todas las
facturas, la parte no comprobada de la línea se manda a **107.01.001 FUNCIONARIOS Y EMPLEADOS**
(deudor, contacto = colaborador) para que la salida del dinero quede conciliada en el mes. Al mes
siguiente, cada factura que llega se "aplica" con un asiento en el diario **`DEUD`**
("BAJIO-FUNCIONARIOS Y EMPLEADOS", id 113): cargo a 201.01.001 del proveedor (conciliado contra la
factura) y abono a 107.01.001 del colaborador. Ejemplo:

```
BAJIO/2026/01083  30-sep  REEMBOLSO JORGE REGALADO 28-30 SEPTIEMBRE 2026   −860.20
   201.01.001  MARIA ENGRACIA GURROLA   460.00  conciliado con FACTU/2026/09/0468
   107.01.001  JORGE REGALADO           400.20  ← no comprobado al 30-sep
DEUD/2026/10/0001  01-oct  APLICACION FACT REMB JORGE REGALADO 28-30 SEP 2026
   201.01.001  GUADALUPE MARISOL FELIX  400.20  conciliado con FACTU/2026/10/0006
   107.01.001  JORGE REGALADO          −400.20
```

Hoy los abonos a 107.01.001 **no se concilian** contra el cargo del reembolso, así que el saldo del
colaborador no dice qué reembolso falta liquidar. La integración sí los concilia (5.8).

**Lo que hará la integración.** DataPixel automatiza exactamente ese ciclo, pero en el orden inverso y
de a una comprobación:

```
DataPixel                                     Odoo 19
─────────                                     ───────
abre el lote (reembolso del colaborador)
  └── POST /lotes  ──────────────────────▶    crea la línea de extracto (BAJIO, −importe,
                                               contacto = colaborador) y el lote de control;
                                               todo el importe queda "pendiente" en la transitoria
por cada comprobación aprobada
  └── POST /lotes/{lote}/comprobaciones ─▶    con CFDI: factura de proveedor + hasta 3 adjuntos,
                                               y concilia su cuenta por pagar contra la línea
                                               no deducible: apunte de la línea a 601.83.001
                                               depósito de sobrante: línea de extracto +importe
                                               el pendiente baja; responde comprobado / pendiente
cuando ya no hay más
  └── POST /lotes/{lote}/cierre  ────────▶    exige pendiente = 0; la línea queda conciliada
```

Odoo es el libro contable. DataPixel es el sistema operativo del gasto.

### 1.2 Qué cambió

| v2.1 (descartada) | v3.0 (vigente) | Motivo |
|---|---|---|
| Un `POST /comprobaciones` con el lote cerrado completo: movimientos, gastos y asignaciones | `POST /lotes` y luego un `POST` por comprobación | Decisión del cliente (30/12/2026). Quita el problema de tamaño: una comprobación trae a lo más 3 archivos. |
| El lote era un registro de control; las líneas de extracto venían aparte como movimientos del EDC | **El lote es la línea de extracto** (el reembolso) | Así lo captura hoy contabilidad. |
| Asignaciones cargo ↔ gasto en el payload | La pertenencia la da la URL: `/lotes/{lote}/comprobaciones` | Un gasto pertenece a un solo lote. |
| Atomicidad por lote completo | Atomicidad por comprobación | Cada envío es independiente. |
| Analítica siempre la del colaborador | **Viene en cada comprobación**; si falta, la del colaborador | El reembolso 24409 cargó a tres analíticas distintas. |
| Gasto sin CFDI: factura con proveedor genérico (pregunta abierta) | Apunte de la línea a 601.83.001, sin factura | Es la práctica actual. |
| Campo `tipo` (`cfdi` / `sin_cfdi`) en la comprobación | **El tipo de comprobación lo deciden los productos de sus líneas** (5.1): factura, no deducible o depósito | Decisión del cliente (30/12/2026). |
| `tipo_gasto` de DataPixel mapeado a producto en `ferommis.expense.type.map` | **Cada línea trae un producto de Odoo** (`producto_codigo`) que DataPixel toma de `GET /catalogos`; la cuenta es la de gasto del producto | Decisión del cliente (30/12/2026): las líneas de la comprobación son las líneas de la factura. |
| Referencias por clave (`producto_codigo`, `analitica_codigo`, `journal_code`, `cuenta_codigo`) | **Par ID de Odoo + clave, los dos obligatorios** (5.1.2) | Decisión del cliente (31/12/2026): DataPixel tiene los catálogos de Odoo; las claves analíticas no son únicas (`020301` está dos veces). |
| Saldo no comprobado: fuera de la integración | **Depósito del sobrante como comprobación** (ficha de depósito), identificado por producto; liquida el lote | Decisión del cliente (30/12/2026); hoy se captura a mano como "RETORNO DE EFECTIVO". |
| (no existía) | **Corte de mes**: el pendiente pasa a 107.01.001 y las comprobaciones posteriores se liquidan contra ese deudor con asientos `DEUD` (5.8) | Decisión del cliente (30/12/2026); es la práctica actual. |
| Flujos de tarjeta corporativa y ciclo de efectivo (retiro, reintegro) | Fuera de esta versión | El flujo real que se automatiza es el reembolso. Se reabre si DataPixel también manda tarjeta o efectivo (pregunta 13). |

### 1.3 Actores

| Actor | Rol |
|---|---|
| DataPixel | Cliente de la API. Abre lotes, envía comprobaciones, cierra y consulta. |
| Colaborador FEROMMIS | Captura el gasto en DataPixel. No toca Odoo. |
| Contadora (DataPixel) | Desglosa y clasifica la factura. Su captura es la fuente. |
| Contabilidad FEROMMIS | Revisa en Odoo, atiende rechazos y lotes que no cierran. |

---

## 2. Entorno técnico

| Componente | Versión |
|---|---|
| Odoo | 19.0 |
| Python | 3.12 |
| PostgreSQL | 16 |
| Dependencias Odoo | `base`, `mail`, `account`, `l10n_mx`, `analytic`, **`account_accountant`** (conciliación, V3) y `l10n_mx_edi` (forma de pago SAT, V6/V8) |
| Enterprise en FEROMMIS | `account_accountant`, `accountant`, `l10n_mx_edi`, `account_reports` y `hr_expense` instalados (verificado en `ferommis261120`) |
| Librerías Python | solo stdlib y lo que ya trae Odoo (`lxml`, `werkzeug`, `psycopg2`). **No añadir dependencias sin aprobación.** |

Notas de Odoo 19 a tener presentes:

- Para REST plano se usa `type='http'` en `@http.route`, **no** `type='json'` ni `type='jsonrpc'`:
  esos tipos imponen el envoltorio JSON-RPC y no dejan controlar el código HTTP de respuesta.
  La respuesta se construye con `request.make_json_response(data, headers=None, cookies=None,
  status=200)` (V1, verificada).
- **Toda ruta lleva `readonly=False`.** En 19 una ruta `auth='none'` corre por omisión en un cursor
  de solo lectura (`odoo/http.py`: `readonly` por omisión = `auth == 'none'`), incluido el POST.
  Aquí hasta un GET escribe la bitácora, de la que depende el rate limit.
- **La base la decide el `dbfilter`.** DataPixel no manda cookie de sesión: con `auth='none'` Odoo
  solo sabe a qué base ir si el `dbfilter` del servidor deja **una**. En el servidor de FEROMMIS
  conviven `ferommis19` y copias como `ferommis261201`: el filtro de la instancia que expone la API
  debe resolver solo a productivo. Si no, todas las rutas responden 404.
- Los grupos ya no cuelgan de `ir.module.category`: `res.groups.privilege_id` →
  `res.groups.privilege.category_id`. `res.groups.category_id` ya no existe.
- `models.Constraint` / `models.UniqueIndex` sustituyen a `_sql_constraints`.
- `account.bank.statement.line` hereda de `account.move`; sus apuntes son `account.move.line`.
- **El cron de conciliación automática de `account_accountant`** (`_cron_try_auto_reconcile_statement_lines`)
  recorre toda línea con `is_reconciled = False`. Un lote abierto lo es durante días: hay que
  excluir las líneas de lote de ese cron para que no las empareje con otra cosa (V11).

---

## 3. Convenciones de código

- Nombre técnico del módulo: **`ferommis_gastos_api`** (es el nombre de la carpeta).
- Campos añadidos a modelos estándar: prefijo `ferommis_`.
- Modelos nuevos: prefijo `ferommis.`.
- Parámetros de sistema: prefijo `ferommis_gastos_api.` (los escribe `res.config.settings`).
- XML IDs: `ferommis_gastos_api.<id>`.
- Referencia externa universal: `FERO-{tabla}-{id}`: `FERO-LOTE-512` para el lote,
  `FERO-GASTO-1042` para la comprobación. Nunca se usa el `id` de DataPixel desnudo.
- Todo string visible pasa por `_()`.
- Excepciones de negocio en los servicios: `ApiError(code, message, ref, field, details)` de
  `services/errors.py`, que la capa de API convierte en la respuesta de la sección 9. En modelos y
  vistas, `UserError` / `ValidationError` como siempre.
- **Los servicios no importan nada de `controllers/`.** `controllers/main.py` importa los servicios;
  el import inverso deja el paquete en un ciclo y el módulo no carga.
- `_logger = logging.getLogger(__name__)`. Nunca se registran API keys, secretos ni contenido
  base64 de archivos.
- Docstring en español, una línea, en todo método público.

---

## 4. Estructura de archivos

Estructura objetivo de la v3.0. Lo marcado **(v3)** es nuevo o cambia respecto al código actual
(detalle en 17.2).

```
ferommis_gastos_api/
├── __init__.py                  # models, services, controllers
├── __manifest__.py
├── README.md                    # instalación y configuración
├── controllers/
│   ├── auth.py                  # decorador ferommis_api_endpoint: API key, HMAC, timestamp, IP,
│   │                            #   rate limit, idempotencia, bitácora y envoltura de respuesta
│   └── main.py                  # (v3) /lotes, /lotes/{id}/comprobaciones, /cierre, /catalogos, /salud
├── models/
│   ├── ferommis_api_client.py
│   ├── ferommis_api_log.py
│   ├── ferommis_gastos_batch.py       # (v3) el lote: una línea de extracto, importe, pendiente, estado
│   ├── ferommis_tax_map.py
│   ├── ferommis_collaborator_map.py   # (v3) + partner_id del colaborador
│   ├── ferommis_expense_type_map.py   # (v3) se retira: el catálogo son los productos
│   ├── product_template.py            # (v3) publicado en DataPixel, clave y comportamiento
│   ├── account_move.py
│   ├── account_bank_statement_line.py # (v3) + exclusión del cron de autoconciliación
│   ├── res_partner.py
│   └── res_config_settings.py
├── services/
│   ├── errors.py                # catálogo de la sección 9 + ApiError
│   ├── schemas.py               # (v3) validación de lote y de comprobación
│   ├── lot_service.py           # (v3) abrir, consultar y cerrar lotes (sustituye a batch_importer)
│   ├── voucher_service.py       # (v3) aplicar una comprobación (orquesta y bloquea el lote)
│   ├── bill_builder.py          # factura de proveedor (se conserva)
│   ├── tax_resolver.py          # (se conserva)
│   ├── attachment_store.py      # (v3) máximo 3 comprobantes
│   ├── bank_builder.py          # (v3) crea la línea de extracto del lote
│   ├── reconciler.py            # (v3) concilia la factura o agrega el apunte de no deducible
│   └── cut_service.py           # (v3) corte de mes y liquidación contra 107.01.001
├── security/
├── data/
│   └── ir_cron.xml              # purga de bitácora
├── views/
├── tests/
└── doc/
```

### `__manifest__.py` (v3)

`depends`: `["base", "mail", "account", "analytic", "l10n_mx", "l10n_mx_edi", "account_accountant", "hr_expense"]`
(`hr_expense` por `can_be_expensed`, 5.1.1).
El resto igual. Ambos módulos ya están instalados en FEROMMIS.

---

## 5. Mapeo DataPixel → Odoo

### 5.1 Mapa de objetos

| DataPixel | Destino en Odoo | Nota |
|---|---|---|
| Lote de comprobación (reembolso) | `account.bank.statement.line` + `ferommis.gastos.batch` | Una línea por lote. El batch es el registro de control (pendiente, estado, comprobaciones). |
| Comprobación con CFDI (`gastos`) | `account.move` `in_invoice` en el diario de compras | Conciliada contra la línea del lote |
| `gasto_linea` | `account.move.line` (`invoice_line_ids`) | Si no hay filas, se sintetiza una línea desde el encabezado |
| `gasto_linea_impuesto` | `tax_ids` de la línea | Vía `ferommis.tax.map` |
| Comprobación de no deducible (por producto) | Apunte a 601.83.001 en el asiento de la línea del lote | Sin factura ni proveedor (5.4) |
| Comprobación de depósito de sobrante (por producto) | `account.bank.statement.line` positiva en el banco del depósito, contrapartida 107.01.001 | 5.4.1 |
| `comprobantes` (máx. 3) | `ir.attachment` sobre la factura, el asiento del lote o la línea del depósito | XML, PDF, foto, ficha |
| `proveedores` | `res.partner` | Clave natural: `vat` (RFC) |
| `lineas[].producto_id` + `producto_codigo` | `product.product` | Producto **publicado** a DataPixel; clave = `ferommis_codigo` (5.1.1, 5.1.2) |
| `cuenta_id` + `cuenta_codigo` | `account.account` | Por ID; la clave confirma `code` (5.1.2) |
| Colaborador (`colaborador_id` + `colaborador_codigo`) | `res.partner` (contacto de la línea) + analítica por omisión | Vía `ferommis.collaborator.map`; ID del mapeo y clave que asigna Odoo (5.1.2) |
| Analítica del gasto (`analitica_id` + `analitica_codigo`) | `account.analytic.account` | Por ID; la clave confirma `code` (ej. `030313`). Viene en la comprobación |

#### 5.1.1 El catálogo de productos

Las líneas de una comprobación **son las líneas de la factura** de Odoo, y cada una trae un producto
de Odoo. DataPixel no mantiene un catálogo de tipos de gasto propio: muestra al colaborador los
productos que Odoo publica en `GET /catalogos` (6.7). Hoy los reembolsos ya se capturan con
productos de servicio que llevan su cuenta de gasto (ej. `COMBUSTIBLE OK` → 601.48.001,
`HOSPEDAJE OK` → 602.49.003, `CASETAS OK` → 602.49.002, `GASTOS DE VIAJE OPERACION` → 601.84.007).

**Publicado = `can_be_expensed` en Verdadero y con `ferommis_codigo`** (`can_be_expensed` es el
campo "Puede ser un gasto" de `hr_expense`). Acuerdo con FEROMMIS (30/12/2026): solo los productos
con `can_be_expensed` cuentan para la conexión con DataPixel. Se exige además la clave porque sin
ella DataPixel no puede referirlos, y las restricciones (10) solo corren sobre los publicados:
`hr_expense` crea productos propios con `can_be_expensed` encendido, y exigirles clave rompería la
actualización de ese módulo. El campo calculado `ferommis_published` resume las dos condiciones. Hoy
nadie usa el campo para otra cosa; contabilidad lo mantiene. En la copia de pruebas se encendió en
los 43 productos usados en facturas de reembolsos de BAJIO (15.1).

Campos nuevos en `product.template` (10):

| Campo | Uso |
|---|---|
| `ferommis_codigo` (char) | Clave con que DataPixel manda el producto. Sin ella el producto no se publica; única por compañía. No se usa `default_code`: 43 de los 82 servicios de compra no lo tienen y otros traen valores como `0%` o `001`, que además usan otros procesos. |
| `ferommis_behavior` | `gasto` (por omisión) / `no_deducible` / `retorno` |

La **cuenta** de cada línea **la decide DataPixel** (decisión del cliente, 31/12/2026): en su pantalla de
captura cada renglón ya lleva producto y cuenta (5.3.2). `cuenta_id` + `cuenta_codigo` son
**obligatorios** en toda línea `gasto` y `no_deducible` (y en la `impuesto_local`), y Odoo usa esa
cuenta. Si es distinta de la cuenta de gasto del producto, se acepta con **`WRN_080`** (Odoo
reproduce). La cuenta del producto sigue siendo la que el catálogo propone a DataPixel, por eso los
publicados deben tenerla explícita (10). Los productos los define contabilidad y deben corresponder
a los tipos de gasto que DataPixel muestra (pregunta 26).

**No deducibles:** puede haber varios productos (casetas, propinas, taxi…), pero **todos comparten
una sola cuenta**, la de no deducibles de ajustes (601.83.001). La línea de un producto
`no_deducible` **trae `cuenta_id` + `cuenta_codigo` obligatorios** y deben ser esa cuenta; si faltan →
`VAL_003`, si es otra → `VAL_022`. Un producto `no_deducible` publicado debe tener esa misma cuenta de gasto (restricción
al guardar), así que la cuenta del payload solo se valida, nunca decide.

**El tipo de comprobación lo deciden los productos de sus líneas:**

| La comprobación | Qué crea |
|---|---|
| Trae `uuid_fiscal` | **Factura** (5.3). Todas sus líneas son líneas de la factura, incluidas las de productos `no_deducible` (van a su cuenta, 601.83.001). Un producto `retorno` → `VAL_004`. |
| Sin `uuid_fiscal` y todas sus líneas son productos `no_deducible` | **No deducible** (5.4): un apunte por línea, sin factura. |
| Sin `uuid_fiscal` y una sola línea de producto `retorno` | **Depósito del sobrante** (5.4.1). `retorno` mezclado con otras líneas → `VAL_004`. |
| Sin `uuid_fiscal` con algún producto `gasto` | `VAL_003` (`uuid_fiscal` requerido). |

Producto inexistente, no publicado o con clave que no corresponde a su ID → `VAL_022` con la lista
(5.1.2). Las líneas
`impuesto_local` (ISH) también traen producto: el `ISH` que ya existe (id 1114, a 602.49.012, usado
en 49 facturas de reembolso), sin impuestos.

Hay que **crear en Odoo** los productos de no deducible (a 601.83.001) y el de retorno
(`RETORNO DE EFECTIVO`): en `ferommis261120` no existe ninguno.

El ID de un producto es el de **`product.product`** (la variante), que es lo que lleva la línea de la
factura; el catálogo manda la variante principal. Productos con variantes: fuera de alcance (hoy
ninguno de los marcados las tiene).

#### 5.1.2 Referencias: ID de Odoo + clave

Decisión del cliente (31/12/2026). DataPixel tiene los catálogos de Odoo (`GET /catalogos`, 6.7), así
que **toda referencia a un catálogo viaja como par**: el ID de Odoo y la clave, con nombres
`<x>_id` + `<x>_codigo` (en el diario, `journal_id` + `journal_code`).

| Par | Clave que confirma | Dónde |
|---|---|---|
| `colaborador_id` + `colaborador_codigo` | `ferommis.collaborator.map.codigo` (lo asigna Odoo) | Lote (6.1) |
| `journal_id` + `journal_code` | `account.journal.code` | Lote (6.1); depósito (5.4.1) |
| `analitica_id` + `analitica_codigo` | `account.analytic.account.code` | Comprobación (5.3, 5.4) |
| `producto_id` + `producto_codigo` | `ferommis_codigo` del producto | Cada línea (5.3, 5.4, 5.4.1) |
| `cuenta_id` + `cuenta_codigo` | `account.account.code` en la compañía | Línea (5.3, 5.4); `propina` (5.3) |
| `vehiculo_id` + `vehiculo_codigo` | `fleet.vehicle.name` (varios no tienen placa) | Línea, opcional (5.3.3) |

Reglas:

1. **Los dos son obligatorios** cuando la referencia viene. Si la referencia es opcional (analítica,
   cuenta de una línea `gasto`, propina, diario del depósito) pueden faltar los dos; uno sin el otro
   → `VAL_003` con `field` = el que falta.
2. El ID es un **entero JSON** positivo (no cadena); si no → `VAL_004`.
3. **El ID decide**: el registro se busca por ID dentro de lo que el catálogo publica (compañía,
   publicado, tipo de diario…). Fuera de eso cuenta como inexistente: `VAL_021` para la analítica y
   el colaborador (mapeo inexistente, de otra compañía o archivado),
   `VAL_022` para producto, cuenta y diario (los mismos códigos que antes daba la clave).
4. **La clave confirma**: si no es la clave vigente del registro → `VAL_022` con
   `details: [{tipo, id, codigo, codigo_odoo, motivo}]`. Es la señal de que el catálogo de DataPixel
   está desactualizado (contabilidad cambió una clave) o de que el ID es de otra base.
5. Todas las referencias se resuelven antes de escribir y sus problemas se reportan juntos (6.2,
   paso 5).

El **colaborador** (v3.8, 31/12/2026) es un par como los demás. Contabilidad da de alta en Odoo cada
colaborador de DataPixel (Gastos FEROMMIS → Configuración → Colaboradores: contacto y analítica por
omisión) y **Odoo le asigna la clave** con la secuencia `COL-0001`, `COL-0002`…; el catálogo la publica
con el ID del mapeo. DataPixel relaciona su colaborador con ese par una sola vez y lo manda al abrir
cada lote. Así ninguna de las dos partes depende de una clave capturada a mano en la otra. Los **impuestos** tampoco llevan ID: no los escoge el colaborador de un
catálogo, salen del CFDI (`clave` + `tasa`, 5.3) y se validan contra el XML.

**Los IDs son de cada base.** Una copia de pruebas comparte los IDs de producción hasta el día en que
se copió; lo creado después ya no coincide. Al cambiar de ambiente (pruebas → producción, o tras
restaurar una copia), DataPixel **descarga el catálogo completo** (`GET /catalogos` sin `desde`) y
reemplaza el suyo. La regla 4 detecta el caso si se olvida.

### 5.2 El lote

| Campo del payload | Destino | Regla |
|---|---|---|
| `external_id` | `ferommis.gastos.batch.external_id` y `ferommis_external_ref` de la línea | Único por compañía. Clave de idempotencia del lote. |
| `colaborador_id` + `colaborador_codigo` | `partner_id` de la línea; analítica por omisión | Obligatorios (5.1.2). Vía `ferommis.collaborator.map` (`partner_id`, `analytic_account_id`). ID inexistente → `VAL_021`; clave que no corresponde → `VAL_022` con `codigo_odoo`. |
| `journal_id` + `journal_code` | `journal_id` de la línea | Obligatorios (5.1.2). Hoy `BAJIO`. Debe ser diario de tipo banco o efectivo con cuenta transitoria; si no → `VAL_022`. |
| `fecha` | `date` de la línea | Fecha del reembolso. |
| `descripcion` | `payment_ref` | Ej. `REEMBOLSO ING. LEOPOLDO NAVARRO 09-15 NOVIEMBRE 2026`. Sin descripción se arma con colaborador y periodo. |
| `importe` | `amount` = **−importe** | Positivo en el payload (lo que se paga al colaborador); la línea lleva el signo de salida. |
| `periodo_inicio`, `periodo_fin` | batch | Informativos. |
| `moneda` | — | Solo MXN; otra → `VAL_004`. |

Al crearse, la línea queda con su liquidez (102.01.003 en BAJIO) y **todo el importe en la cuenta
transitoria** del diario. Ese saldo transitorio es el **pendiente** del lote.

### 5.3 La comprobación con CFDI

Se arma como la factura de la v2.1 (lo que sigue es la regla vigente):

| Campo | Campo Odoo | Regla |
|---|---|---|
| `external_id` | `ferommis_external_ref` = `FERO-GASTO-{id}` | Único por compañía. Clave de idempotencia. |
| `analitica_id` + `analitica_codigo` | `analytic_distribution` de cada línea, 100 % | Par opcional (5.1.2). Si no viene, la del colaborador del lote. ID desconocido → `VAL_021`. |
| `producto_id` + `producto_codigo` (línea) | `product_id` y cuenta | Obligatorios; producto publicado (5.1.1, 5.1.2) |
| `fecha` | `date` | |
| `no_factura` | `ref` | |
| `fecha_factura` | `invoice_date` | |
| `proveedor.rfc`, `proveedor.nombre` | `partner_id` | Por `vat`; si no existe se crea (`WRN_030`) |
| `rfc_receptor` | validación | Debe ser el RFC de la compañía (`FER110504SA0`); si no → `VAL_020` |
| `uuid_fiscal` | `ferommis_cfdi_uuid` | Su presencia hace de la comprobación una factura (5.1.1); único por compañía (`VAL_032`) |
| `forma_pago_cfdi` | `l10n_mx_edi_payment_method_id` | Por `code` en `l10n_mx_edi.payment.method`. El campo es computado y en facturas **manda la forma de pago del proveedor** al recalcular: escribirlo después de fijar el proveedor y comprobar que se conserva. Desconocido → `VAL_024`. |
| `moneda` | `currency_id` | Solo MXN |
| `totales.*` | validación cruzada | 5.6 |
| `imp_hospedaje` | validación | El ISH viene como línea `impuesto_local` con el producto `ISH` (602.49.012) |
| `propina` | línea extra | `cuenta_id` + `cuenta_codigo` opcionales; sin cuenta → cuenta de no deducibles |
| `ajuste_edc` | línea extra | Cuenta configurable (pregunta 8) |
| `no_deducible_nota` | `narration` | La no deducibilidad la dan los productos `no_deducible` de las líneas; `es_no_deducible` desaparece |
| `datos_adicionales` | `name` de las líneas de concepto | Objeto opcional con los campos propios del tipo de gasto (5.3.1) |
| `comprobantes` | adjuntos de la factura | Factura: **el XML es obligatorio** (`VAL_003`); se verifica contra `uuid_fiscal` y el RFC emisor (`VAL_041`) y se registra como CFDI recibido (`l10n_mx_edi.document`, estado `invoice_received`), igual que cuando contabilidad sube el XML: así la factura tiene el folio fiscal de Odoo (`l10n_mx_edi_cfdi_uuid`) y entra a la revisión de estado SAT estándar (V14) |

`VAL_032` revisa el UUID contra `ferommis_cfdi_uuid` **y** contra `l10n_mx_edi_cfdi_uuid`: una factura
capturada a mano en Odoo (con su XML) también cuenta como registrada.

Líneas e impuestos:

- `lineas` es **obligatorio** (al menos una línea `concepto` con producto; si no → `VAL_003`). Ya no
  se sintetiza una línea desde el encabezado.
- `tipo = concepto` → línea con el producto y la cuenta que manda DataPixel; `impuesto_local` →
  línea con el producto `ISH` y su cuenta, sin impuestos; `descuento_global` → importe negativo.
  `cuenta_id` + `cuenta_codigo` obligatorios; debe ser una cuenta de `cuentas` del catálogo o la de
  no deducibles (sin resolver → `VAL_022`; distinta de la del producto → `WRN_080`).
- Los impuestos de la línea salen de `lineas[].impuestos` (lo que dice el CFDI), no de los impuestos
  por omisión del producto.
- `ferommis.tax.map`: `clave` (`IVA16`, `IVA8`, `IVA0`, `EXENTO`, `RET_IVA`, `RET_ISR`, `IEPS`,
  `NO_OBJETO`) + `tasa` → `account.tax`. `ISH` nunca es impuesto, siempre línea. `NO_OBJETO` →
  "No objeto de impuesto" (id 62 en FEROMMIS, 1,279 líneas en 2026). Combustible: 5.3.3.

El importe con que la comprobación **cubre el lote** es el `amount_total` de la factura contabilizada
(incluye propina y ajuste, que son líneas de la misma factura).

#### 5.3.1 Datos adicionales en la etiqueta

Cada tipo de gasto de DataPixel trae campos propios (en alimentos: `motivo_alimento`,
`tipo_alimento`, `nombre_colaboradores`, `observacion`, `fecha_real`). Decisión del cliente
(31/12/2026): van en la **etiqueta** (`name`) de cada línea de concepto, en un segundo renglón, para que
se vean en el auxiliar y en las líneas analíticas (que copian la etiqueta):

```
SERVICIOS DE CAFETERÍA AL 16%
Motivo alimento: Otros · Tipo alimento: Comida · Nombre colaboradores: Alberto Tadeo Peña · Observacion: Visita cliente Luis L · Fecha real: 09/09/2026
```

- `datos_adicionales` es un objeto opcional `{campo: valor}`. Los campos no se fijan: el nombre se
  muestra con espacios y mayúscula inicial (`motivo_alimento` → "Motivo alimento"); una fecha
  `AAAA-MM-DD` se muestra `dd/mm/aaaa`; se respeta el orden en que llegan; valores vacíos se omiten.
- Valores: texto o número. Un objeto o una lista → `VAL_004`.
- El segundo renglón tiene tope de **500 caracteres**; más → `VAL_004` con `field = datos_adicionales`.
- Va en cada línea de concepto (si la factura trae varios conceptos, se repite: los datos son de la
  comprobación). No va en ISH, propina, ajuste, impuestos ni cuenta por pagar.
- No deducible (fase 5): mismo renglón en la etiqueta de cada apunte.

#### 5.3.3 Gasolina: base gravada y parte no objeto; vehículo

Decisión del cliente (31/12/2026), resuelve la pregunta 5. El CFDI de gasolina trae **un solo
concepto** con el IEPS incluido en el precio, sin desglosar. DataPixel lo parte en dos líneas, con el
**mismo producto** y la misma cuenta:

| Línea | Importe | Impuestos |
|---|---|---|
| Base gravada (`descripcion` = la del CFDI) | IVA del XML ÷ 0.16, ajustable en DataPixel ("Guardar base") | `IVA16` con el IVA del XML |
| "Parte no objeto de IVA" | concepto − base | `NO_OBJETO` (tasa 0) |

No hay impuesto IEPS. Es lo que contabilidad hace hoy a mano. Ejemplo real: ARCO `BI-68081`, 35 L ×
20.77123 = 726.99, IVA 113.01, total 840.00; DataPixel manda 706.29 + 20.70 a 601.48.001; en
`ferommis261120` es `FACTU/2026/09/0156` (capturada a mano con 706.31 + 20.68, el mismo IVA). La base
puede variar unos centavos según quién la calcule; Odoo respeta la de DataPixel y el IVA siempre
queda el del CFDI (V5).

**Vehículo.** La pantalla de DataPixel tiene la columna Vehículo por renglón. Va al campo Vehículo de la
línea de factura (`vehicle_id`, módulo `account_fleet`, ya instalado; 40 vehículos en FEROMMIS). Par
opcional `vehiculo_id` + `vehiculo_codigo` (5.1.2) tomado de `vehiculos` en `GET /catalogos`; la clave
es el **nombre** del vehículo en Odoo porque varios no tienen placa. "OTRO" o vacío → línea sin
vehículo. Al contabilizar, `account_fleet` registra el servicio "factura de proveedor" en el vehículo;
por eso el grupo de integración lee vehículos, modelos, marcas y tipos de servicio y crea servicios
(acceso por modelo, sin abrirle la flotilla).

#### 5.3.2 Referencia: la pantalla de DataPixel

La captura "Detalle del gasto" de DataPixel muestra la **factura como quedará en Odoo**: proveedor y
RFC, referencia, folio fiscal, y por renglón producto, cuenta, cantidad, precio, descuento, impuestos e
importe; abajo subtotal, IVA y total. Tiene botones "Editar líneas" y "Corregir importes": lo que llega
a Odoo ya fue revisado ahí. Ejemplo real: CAFE SIRENA `SOCVS-101182`, $133.00, producto "Alimentos
de operación" a 601.84.007, IVA 16 %; en `ferommis261120` es `FACTU/2026/09/0397` (capturada a mano con
el producto GASTOS DE VIAJE OPERACION, la misma cuenta, analítica 020301 id 65) conciliada contra el
reembolso `BAJIO/2026/01072`. La pantalla no muestra analítica: sale del colaborador.

### 5.4 La comprobación de no deducible

Comprobación sin `uuid_fiscal` cuyas líneas son todas productos `no_deducible`: gastos sin
comprobante fiscal (casetas, propinas, taxi). No se crea factura: por cada línea se agrega un apunte
al asiento de la línea del lote, tomando ese importe de la transitoria (después del corte, asiento
`DEUD`, 5.8).

| Campo | Destino | Regla |
|---|---|---|
| `external_id` | `ferommis_external_ref` de los apuntes | Único por compañía |
| `fecha` | informativo (el apunte lleva la fecha de la línea) | |
| `concepto` | `name` del apunte si la línea no trae `descripcion` | |
| `lineas[].producto_id` + `producto_codigo` | `product_id` y cuenta del apunte | Producto `no_deducible` (cuenta de gasto del producto, hoy 601.83.001) |
| `lineas[].descripcion` | `name` del apunte | |
| `lineas[].importe` | débito del apunte | Positivo |
| `lineas[].cuenta_id` + `cuenta_codigo` | validación | **Obligatorios**; deben ser la cuenta de no deducibles (601.83.001, `cuenta_no_deducibles` del catálogo). Faltan → `VAL_003`; otra → `VAL_022` |
| `importe` | validación | Opcional; si viene debe ser la suma de las líneas (`VAL_030`) |
| `analitica_id` + `analitica_codigo` | `analytic_distribution` | Par opcional; si no viene, la del colaborador |
| `comprobantes` | adjuntos del asiento de la línea | Foto del ticket, hasta 3 |

Es lo que contabilidad hace hoy (líneas 24411, 24626, 24631, 24633). La vía de Odoo para agregar ese
apunte parcial es la verificación V9.

### 5.4.1 La comprobación de depósito de sobrante

Comprobación sin `uuid_fiscal` con una sola línea, de producto `retorno` (`RETORNO DE EFECTIVO`): el
colaborador regresa el dinero que no usó y manda la ficha de depósito. Es un **movimiento bancario real**, así que se registra como línea de extracto, igual
que hoy (`BAJIO/2026/01260`, "RETORNO DE EFECTIVO JORGE REGALADO", +2,235.00 contra 107.01.001):

| Campo | Destino | Regla |
|---|---|---|
| `external_id` | `ferommis_external_ref` de la línea del depósito | Único por compañía |
| `lineas[0].producto_id` + `producto_codigo` | comportamiento | Producto `retorno`; su cuenta no se usa (la contrapartida es siempre 107.01.001) |
| `fecha` | `date` de la línea | **Fecha real del depósito** en el banco (en un mes ya bloqueado: pregunta 25) |
| `lineas[0].importe` | `amount` (positivo) | `importe` del encabezado, si viene, debe coincidir |
| `journal_id` + `journal_code` | `journal_id` | Par opcional: banco donde se depositó; por omisión el del lote. Hoy casi siempre BAJIO, a veces BBVA |
| `referencia` | `payment_ref` | Folio de la ficha; la línea se describe `RETORNO DE EFECTIVO <colaborador> <fecha>` |
| `comprobantes` | adjuntos de la línea del depósito | La ficha |

Asientos:

- **Línea del depósito** (contacto = colaborador): liquidez +importe; la transitoria completa se
  reclasifica a 107.01.001 (`edit_reconcile_line` sobre la transitoria, V9; no
  `set_account_bank_statement_line`, que además crea reglas de conciliación automática).
- **Antes del corte:** en el asiento de la línea del lote se agrega un apunte a 107.01.001 por el
  importe (mismo mecanismo que el no deducible, V9), y se concilia contra el 107.01.001 de la línea
  del depósito. El pendiente baja.
- **Después del corte:** el 107.01.001 de la línea del depósito se concilia directo contra
  `debtor_line_id`. El pendiente (residual del deudor) baja.

La línea del depósito lleva `ferommis_batch_id` y queda fuera del cron de autoconciliación (V11).
Contabilidad **deja de capturar a mano** los "RETORNO DE EFECTIVO" de los colaboradores que pasen por
DataPixel; si no, el depósito queda duplicado. Otros retornos que no vienen de un reembolso
(devoluciones de proveedores, como "DEVOLUCION SILLA DE COSTCO") siguen siendo manuales.

### 5.5 Pendiente y cierre

```
pendiente = importe del lote − Σ facturas (amount_total) − Σ no deducibles − Σ depósitos
```

- Una comprobación cuyo importe **excede el pendiente** se rechaza con `VAL_031` sin escribir nada.
- Cuando el pendiente llega a 0, la transitoria desaparece y la línea queda `is_reconciled`. El
  lote pasa a `conciliado` solo.
- `POST /cierre` exige pendiente = 0 (si no → `VAL_031` con el pendiente en `details`) y deja el
  lote `cerrado`: ya no admite comprobaciones (`BIZ_012`).
- Diferencias de centavos al cierre: pendiente de definir (pregunta 8). Hasta entonces, rechazo.
- Si el lote **no se completa en el mes**, se hace el corte de 5.8 y desde ahí el pendiente es el
  saldo deudor del colaborador por ese lote.

### 5.8 Corte de mes: Funcionarios y Empleados

**Corte.** A fin de mes, todo lote abierto con pendiente > 0 se corta:

1. La transitoria que queda en el asiento de la línea se reclasifica completa a la cuenta de
   funcionarios y empleados (**107.01.001**, configurable), con contacto = colaborador y la
   analítica del colaborador. En `account_accountant` es `set_account_bank_statement_line(suspense,
   107.01.001)`, que cambia la cuenta de toda la transitoria (V9, V13).
2. La línea queda conciliada (`is_reconciled`): la salida del dinero cierra en el mes.
3. El apunte 107.01.001 de la línea queda **abierto** como deudor del colaborador; se guarda en el
   lote (`debtor_line_id`). El lote pasa a `en_deudor`.

El corte se hace una sola vez por lote; después de él ya no se toca el asiento de la línea.

**Liquidación.** Toda comprobación que llegue a un lote `en_deudor` se aplica sin tocar la línea:

| Comprobación | Asiento |
|---|---|
| Con CFDI | La factura se crea igual (5.3). Además, un asiento en el diario de liquidación (**`DEUD`**, configurable): cargo 201.01.001 al proveedor por el `amount_total`, **conciliado contra la factura**; abono 107.01.001 al colaborador, **conciliado contra `debtor_line_id`** (parcial). |
| No deducible | Asiento `DEUD`: cargo a 601.83.001 con su analítica; abono 107.01.001 al colaborador, conciliado contra `debtor_line_id`. Los comprobantes se adjuntan a ese asiento. |
| Depósito | Sin asiento `DEUD`: la línea del depósito ya abona 107.01.001; se concilia contra `debtor_line_id` (5.4.1). |

El pendiente es el **residual de `debtor_line_id`**. Excederlo → `VAL_031`. Cuando llega a 0, el lote
queda `conciliado` y puede cerrarse. Un asiento `DEUD` por comprobación, como hoy, con referencia
`APLICACION FACT REMB <colaborador> <periodo>` y `ferommis_external_ref` de la comprobación.

**Fechas.** Después del corte, el mes del lote se considera cerrado: la factura y el asiento `DEUD`
llevan como fecha contable la de recepción (hoy, hora de México); `invoice_date` sigue siendo la
fecha del CFDI. Antes del corte, la fecha contable es la de la comprobación. (Es lo que se ve en los
datos: la factura del ejemplo de 1.1 es `FACTU/2026/10/…` para un reembolso de septiembre.)

**Quién dispara el corte: DataPixel**, con `POST /lotes/{lote}/corte` (6.5). Odoo no corta por su
cuenta: no hay cron ni botón de corte (decisión del cliente, 30/12/2026). Si un lote llega al cierre
contable sin corte, su línea queda con transitoria; contabilidad lo ve en la lista de lotes abiertos.

**Saldo que no se gastó.** El colaborador lo regresa con una comprobación de **depósito** (5.4.1), que
liquida el deudor igual que una factura. Si aun así queda residual (el colaborador no depositó), el
lote no se puede cerrar por API y contabilidad lo resuelve en Odoo (hoy hay abonos a 107.01.001
desde nómina, diario `NOM`).

### 5.6 Validación de importes de una factura

```
suma(lineas.importe, sin las de tipo impuesto_local)  ≟ subtotal - descuento
suma(lineas.importe de tipo impuesto_local)           ≟ imp_hospedaje
suma(impuestos trasladados)                           ≟ iva + otros_impuestos
suma(impuestos retenidos)                             ≟ ret_iva + ret_isr
subtotal - descuento + traslados - retenciones + imp_hospedaje  ≟ total
```

El ISH se cuenta una sola vez, en `imp_hospedaje`. Una segunda barrera compara el `amount_total` de
la factura ya creada contra `total + propina + ajuste_edc`.

- Diferencia ≤ `tolerancia_centavos` (0.02): se fuerza el valor recibido y se emite `WRN_010`
  (forzar depende de V5; mientras tanto solo advertencia, sin decir "ajustada").
- Diferencia mayor: se rechaza la comprobación con `VAL_030`.

### 5.7 Reenvíos, correcciones y borrados

| Situación | Comportamiento |
|---|---|
| Lote reenviado idéntico | Se devuelve el existente (200) |
| Lote reenviado con otro importe, diario o colaborador | `BIZ_011` |
| Comprobación reenviada idéntica al mismo lote | Se devuelve la existente (200) |
| Comprobación ya aplicada, llega modificada | `BIZ_010`. Para corregir, se revierte y se manda de nuevo |
| Comprobación que ya pertenece a **otro** lote | `BIZ_013` |
| Comprobación a lote cerrado | `BIZ_012` |
| Comprobación revertida (`POST .../reversion` con `motivo`) | Se quita de la línea del lote (desconciliar), se revierte la factura con nota de crédito conciliada contra la original, y el pendiente sube. Sin CFDI: se quita el apunte. (Regla contable: pregunta 6.) |
| Lote cancelado (reembolso que no se pagó) | Solo con pendiente = importe (sin comprobaciones vivas): se anula la línea. Pregunta 17. |

Ninguna de estas situaciones borra una factura o una línea ajena. La primera versión de
`bank_builder` borraba líneas existentes; eso quedó prohibido (17.1 de la v2.1).

---

## 6. Contrato de la API

Base: `https://<host>/api/v1/ferommis`
`Content-Type: application/json; charset=utf-8`. Importes como `string` decimal con dos decimales
(**no `float`**). Fechas `YYYY-MM-DD`; marcas de tiempo ISO 8601 en UTC.

Cabeceras obligatorias:

```
X-API-Key: <api key>
X-Timestamp: <epoch segundos>
X-Signature: <HMAC-SHA256 hex de (timestamp + "." + raw_body)>
X-Idempotency-Key: <uuid v4>      # obligatorio en POST
```

Envoltura de respuesta, idéntica en todos los endpoints:

```json
{ "success": true,  "data": { }, "error": null, "warnings": [], "request_id": "a3f1…" }
{ "success": false, "data": null, "error": { "code": "VAL_031", "message": "…", "ref": "FERO-GASTO-1042", "field": "total", "details": [] }, "warnings": [], "request_id": "a3f1…" }
```

### 6.1 `POST /lotes` — abrir un lote

```json
{
  "external_id": "FERO-LOTE-512",
  "colaborador_id": 7,
  "colaborador_codigo": "COL-0007",
  "journal_id": 12,
  "journal_code": "BAJIO",
  "fecha": "2026-11-15",
  "periodo_inicio": "2026-11-09",
  "periodo_fin": "2026-11-15",
  "descripcion": "REEMBOLSO ING. LEOPOLDO NAVARRO 09-15 NOVIEMBRE 2026",
  "importe": "22265.35",
  "moneda": "MXN"
}
```

**Respuesta `201`** (`200` si ya existía idéntico):

```json
{ "success": true,
  "data": {
    "lote": "FERO-LOTE-512", "batch_id": 41, "statement_line_id": 24631,
    "move_name": "BAJIO/2026/01294", "estado": "abierto",
    "colaborador": "COL-0007", "colaborador_id": 7, "journal_id": 12, "journal_code": "BAJIO", "fecha": "2026-11-15",
    "importe": "22265.35", "comprobado": "0.00", "pendiente": "22265.35"
  },
  "error": null, "warnings": [], "request_id": "…" }
```

### 6.2 `POST /lotes/{lote}/comprobaciones` — agregar una comprobación

Factura (trae `uuid_fiscal`):

```json
{
  "external_id": "FERO-GASTO-1042",
  "analitica_id": 54, "analitica_codigo": "030318",
  "fecha": "2026-11-13",
  "no_factura": "H116141",
  "fecha_factura": "2026-11-13",
  "proveedor": { "rfc": "BEI0000000XX", "nombre": "BEIRAVIA" },
  "rfc_receptor": "FER110504SA0",
  "uuid_fiscal": "07032CAD-F667-47FB-AAEA-428E5619D97B",
  "forma_pago_cfdi": "04",
  "moneda": "MXN",
  "totales": {
    "subtotal": "6251.14", "descuento": "0.00",
    "iva": "1000.18", "ret_iva": "0.00", "ret_isr": "0.00",
    "imp_hospedaje": "183.64", "otros_impuestos": "0.00",
    "total": "7434.96"
  },
  "propina": { "importe": "0.00", "cuenta_id": null, "cuenta_codigo": null },
  "datos_adicionales": { "motivo_hospedaje": "Visita a planta", "fecha_real": "2026-11-12" },
  "ajuste_edc": "0.00",
  "lineas": [
    { "orden": 1, "tipo": "concepto", "descripcion": "HOSPEDAJE",
      "producto_id": 1102, "producto_codigo": "HOSPEDAJE", "cuenta_id": 790, "cuenta_codigo": "602.49.003",
      "cantidad": "1.000", "precio": "6251.140000", "descuento": "0.00", "importe": "6251.14",
      "impuestos": [ { "clave": "IVA16", "tasa": "0.160000", "base": "6251.14", "importe": "1000.18" } ] },
    { "orden": 2, "tipo": "impuesto_local", "descripcion": "ISH",
      "producto_id": 1114, "producto_codigo": "ISH", "cuenta_id": 812, "cuenta_codigo": "602.49.012",
      "cantidad": "1.000", "precio": "183.640000", "descuento": "0.00", "importe": "183.64",
      "impuestos": [] }
  ],
  "comprobantes": [
    { "tipo": "xml", "nombre_original": "H116141.xml", "mime": "application/xml",
      "tamano_bytes": 8412, "contenido_base64": "PD94bWw…" },
    { "tipo": "pdf", "nombre_original": "H116141.pdf", "mime": "application/pdf",
      "tamano_bytes": 142880, "contenido_base64": "JVBERi0…" }
  ]
}
```

(Tomado de la factura real `FACTU/2026/11/0129` del reembolso 24631; el RFC del proveedor es
ilustrativo. La línea 1 toma la cuenta del producto `HOSPEDAJE OK`, 602.49.003; la 2, la del producto
`ISH`, 602.49.012.)

No deducible:

```json
{
  "external_id": "FERO-GASTO-1050",
  "analitica_id": 54, "analitica_codigo": "030318",
  "fecha": "2026-11-14",
  "concepto": "Casetas y propinas sin comprobante",
  "importe": "1499.25",
  "lineas": [
    { "producto_id": 2301, "producto_codigo": "ND-CASETAS", "descripcion": "Casetas sin comprobante",
      "cuenta_id": 845, "cuenta_codigo": "601.83.001", "importe": "1250.00" },
    { "producto_id": 2302, "producto_codigo": "ND-PROPINAS", "descripcion": "Propinas",
      "cuenta_id": 845, "cuenta_codigo": "601.83.001", "importe": "249.25" }
  ],
  "comprobantes": [
    { "tipo": "foto", "nombre_original": "ticket.jpg", "mime": "image/jpeg",
      "tamano_bytes": 310224, "contenido_base64": "/9j/4AAQ…" }
  ]
}
```

Depósito de sobrante:

```json
{
  "external_id": "FERO-GASTO-1061",
  "fecha": "2026-12-04",
  "importe": "2235.00",
  "journal_id": 12, "journal_code": "BAJIO",
  "referencia": "Ficha 004417",
  "lineas": [
    { "producto_id": 2310, "producto_codigo": "RETORNO", "descripcion": "RETORNO DE EFECTIVO",
      "importe": "2235.00" }
  ],
  "comprobantes": [
    { "tipo": "foto", "nombre_original": "ficha.jpg", "mime": "image/jpeg",
      "tamano_bytes": 201554, "contenido_base64": "/9j/4AAQ…" }
  ]
}
```

(`HOSPEDAJE`, `ISH`, `ND-CASETAS`, `ND-PROPINAS` y `RETORNO` son claves `ferommis_codigo` ilustrativas;
las asigna contabilidad al marcar `can_be_expensed`. Los IDs también son ilustrativos: DataPixel los
toma de `GET /catalogos` de la base a la que se conecta, 5.1.2.)

**Respuesta `201`** (`200` si ya existía idéntica):

```json
{ "success": true,
  "data": {
    "comprobacion": "FERO-GASTO-1042", "comportamiento": "factura", "aplicacion": "linea",
    "move_id": 153621, "move_name": "FACTU/2026/11/0129", "importe": "7434.96",
    "lote": { "lote": "FERO-LOTE-512", "estado": "abierto",
              "importe": "22265.35", "comprobado": "7434.96", "pendiente": "14830.39" }
  },
  "error": null, "warnings": [], "request_id": "…" }
```

No deducible: `move_id` es el asiento del lote (o el `DEUD`) y se agrega `move_line_ids` (un apunte
por línea). Depósito: `statement_line_id` y `move_id` de la línea del depósito.

**Orden de proceso** (una transacción; cualquier fallo revierte solo esta comprobación):

1. Validar estructura, firma y límites (8.3).
2. **Bloquear el lote** (`lock_for_update()` del ORM de Odoo 19, `FOR UPDATE SKIP LOCKED`; ocupado →
   `BIZ_014`, reintentar): dos comprobaciones simultáneas del mismo lote no pueden leer el mismo
   pendiente.
3. Lote existe (`NOT_FOUND`; se revisa antes de bloquear).
4. Idempotencia de negocio (5.7): reenvío idéntico → 200 aunque el lote ya esté cerrado; después,
   lote cerrado o cancelado → `BIZ_012`. "Idéntico" = misma huella SHA-256 del payload
   (`ferommis_payload_hash`; los comprobantes entran por su propia huella).
5. Resolver catálogos por ID y confirmar cada clave (analítica, productos publicados, cuentas,
   diario; impuestos por `clave` + `tasa`); faltantes o claves que no corresponden →
   `VAL_021`/`VAL_022` con la lista completa (5.1.2). Decidir el tipo de comprobación por sus productos
   (5.1.1).
6. Validar importes (5.6) y que el importe no exceda el pendiente (`VAL_031`).
7. Con CFDI: proveedor por RFC, factura, `action_post()`, adjuntos (y verificación del XML), y
   conciliación contra la línea del lote o, si el lote está `en_deudor`, asiento `DEUD` conciliado
   contra la factura y contra el deudor (5.8). No deducible: apunte en la línea o asiento `DEUD`.
   Depósito: línea de extracto del depósito y conciliación de su 107.01.001 (5.4.1).
8. Recalcular pendiente y estado del lote; responder.

### 6.3 `GET /lotes/{lote}`

Estado del lote: importe, comprobado, pendiente, estado, línea de extracto, y la lista de
comprobaciones con su `move_id`, `move_name`, importe, tipo y estado. Inexistente → `NOT_FOUND`.

### 6.4 `POST /lotes/{lote}/cierre`

Sin cuerpo (o `{}`). Pendiente = 0 → `cerrado`. Pendiente ≠ 0 → `VAL_031` con el pendiente.
Ya cerrado → devuelve el estado (idempotente).

### 6.5 `POST /lotes/{lote}/corte`

Cuerpo `{ "fecha_corte": "2026-11-30" }` (opcional; por omisión la fecha de la línea). Aplica 5.8.
Respuestas: lote abierto con pendiente > 0 → 200 con `estado: en_deudor`, `pendiente` y el
`debtor_line_id`; ya cortado → 200 con el mismo estado (idempotente); pendiente 0 → 200 sin cambios
(`conciliado`); cerrado → `BIZ_012`.

En `POST /comprobaciones` la respuesta indica cómo se aplicó: `"aplicacion": "linea"` (antes del
corte) o `"aplicacion": "deudor"` con el `move_id` del asiento `DEUD` en `liquidation_move_id`.

### 6.6 `POST /lotes/{lote}/comprobaciones/{comprobacion}/reversion`

Cuerpo `{ "motivo": "…" }`. Ver 5.7. Hasta su fase responde `SRV_002`.

### 6.7 `GET /catalogos`

Es lo que DataPixel muestra al colaborador para armar la comprobación. Devuelve:

Todo lo que DataPixel puede referir sale con **`id` y `codigo`**, el par que luego manda (5.1.2):

- **`productos`**: los publicados (5.1.1), con `id` (de `product.product`), `codigo`
  (`ferommis_codigo`), `nombre`, `comportamiento` (`gasto` / `no_deducible` / `retorno`), `cuenta`
  (`{id, codigo, nombre}` de la cuenta de gasto), `impuestos` por omisión (claves de
  `ferommis.tax.map`, informativas) y `activo`.
- **`cuenta_no_deducibles`**: `{id, codigo, nombre}` de la cuenta de ajustes (601.83.001).
- **`cuentas`**: `{id, codigo, nombre}` de las cuentas de gasto de la compañía (tipos gasto y costo
  directo: 124 en `ferommis261120`), para `cuenta_id` de una línea o de la propina.
- **`colaboradores`**: `{id, codigo, nombre}` del mapeo (la clave la asigna Odoo) y su analítica por
  omisión (`analitica_id`, `analitica_codigo`).
- **`analiticas`**: `{id, codigo, nombre, plan}` de las que tienen código.
- **`diarios`**: `{id, codigo, nombre, tipo}` de banco y efectivo.
- **`vehiculos`**: `{id, codigo, placa, modelo}` de la flotilla (`codigo` = nombre en Odoo, 5.3.3).
- **`impuestos`**: `{clave, tasa}` mapeados (sin ID: salen del CFDI, 5.1.2).

```json
{ "productos": [ { "id": 1102, "codigo": "HOSPEDAJE", "nombre": "HOSPEDAJE OK",
                   "comportamiento": "gasto",
                   "cuenta": { "id": 790, "codigo": "602.49.003", "nombre": "Hospedaje" },
                   "impuestos": ["IVA16"], "activo": true } ],
  "cuenta_no_deducibles": { "id": 845, "codigo": "601.83.001", "nombre": "No deducibles" },
  "cuentas": [ { "id": 790, "codigo": "602.49.003", "nombre": "Hospedaje" } ],
  "colaboradores": [ { "id": 7, "codigo": "COL-0007", "nombre": "LEOPOLDO NAVARRO",
                       "analitica_id": 54, "analitica_codigo": "030318" } ],
  "analiticas": [ { "id": 54, "codigo": "030318", "nombre": "030318 …", "plan": "…" } ],
  "diarios": [ { "id": 12, "codigo": "BAJIO", "nombre": "BANCO BAJIO", "tipo": "bank" } ],
  "impuestos": [ { "clave": "IVA16", "tasa": "0.160000" } ] }
```

(IDs ilustrativos.)

Parámetro opcional `?desde=<fecha ISO>`: en `productos`, solo los modificados desde esa fecha, con los
que dejaron de publicarse marcados `activo: false`, para que DataPixel sincronice sin bajar todo. Las
demás listas salen completas. Al cambiar de base, catálogo completo sin `desde` (5.1.2).
Un producto que dejó de tener `can_be_expensed` y llega en una comprobación → `VAL_022`.

### 6.8 `GET /salud`

Conectividad, versión del módulo, compañía. Sin efectos.

---

## 7. Tratamiento contable

### 7.1 Apertura del lote

```
Línea de extracto en BAJIO, fecha del reembolso, contacto = colaborador
  102.01.003  BAJIO (liquidez)           abono   22,265.35
  102.01.01   transitoria                cargo   22,265.35   ← pendiente
```

### 7.2 Comprobación con CFDI

```
Factura FACTU (contabilizada)
  602.49.003  hospedaje      cargo  6,251.14   (analítica 030318)
  602.49.012  ISH            cargo    183.64   (analítica 030318)
  119.01.001  IVA acreditable cargo  1,000.18
  201.01.001  proveedor      abono  7,434.96

Conciliación (set_line_bank_statement_line con el apunte 201.01.001 de la factura):
  la transitoria baja 7,434.96 y aparece en la línea del lote
  201.01.001  proveedor      cargo  7,434.96   conciliado contra la factura
```

### 7.3 Comprobación de no deducible

```
En el asiento de la línea del lote:
  la transitoria baja 1,499.25
  601.83.001  no deducibles  cargo  1,499.25   (analítica 030318, contacto colaborador)
```

### 7.3.1 Depósito de sobrante

```
Línea de extracto BAJIO 04-dic  RETORNO DE EFECTIVO LEOPOLDO NAVARRO 04-DIC   +2,235.00
  102.01.003  BAJIO                       cargo  2,235.00
  107.01.001  colaborador                 abono  2,235.00

Antes del corte, en el asiento de la línea del lote:
  la transitoria baja 2,235.00
  107.01.001  colaborador                 cargo  2,235.00   conciliado con el abono de arriba
Después del corte: el abono de arriba se concilia contra debtor_line_id.
```

### 7.4 Cierre

Con el último movimiento el asiento de la línea queda: liquidez + N apuntes 201.01.001 + apuntes
601.83.001, sin transitoria. Es idéntico al que hoy captura contabilidad (línea 24631).

### 7.6 Corte de mes y liquidación

```
Corte al 30-nov (pendiente 14,830.39), en el asiento de la línea del lote:
  102.01.01   transitoria          abono  14,830.39   (desaparece)
  107.01.001  funcionarios y emp.  cargo  14,830.39   contacto colaborador ← debtor_line_id

Comprobación con CFDI recibida el 03-dic (factura de 1,028.00):
  FACTU/2026/12/…  (fecha contable 03-dic, invoice_date la del CFDI)
     gasto / IVA                cargo   1,028.00
     201.01.001 proveedor       abono   1,028.00
  DEUD/2026/12/…   APLICACION FACT REMB <colaborador> <periodo>
     201.01.001 proveedor       cargo   1,028.00   conciliado con la factura
     107.01.001 colaborador     abono   1,028.00   conciliado (parcial) con debtor_line_id

Residual de debtor_line_id = pendiente del lote = 13,802.39
```

### 7.5 No deducibles con CFDI

Una comprobación con CFDI cuyas líneas usan productos `no_deducible` → esas líneas van a la cuenta del
producto (601.83.001) dentro de la misma factura. Tratamiento del IVA pendiente (pregunta 4);
mientras tanto se conservan los impuestos de la línea y se emite `WRN_050`.

---

## 8. Seguridad

### 8.1 Autenticación

Decorador `@ferommis_api_endpoint` en `controllers/auth.py`:

1. Leer `X-API-Key`, buscar `ferommis.api.client` por prefijo y comparar `api_key_hash` (SHA-256)
   con `hmac.compare_digest`. La búsqueda incluye archivados (`active_test=False`): un cliente
   archivado responde `AUTH_002`.
2. `X-Timestamp` dentro de ±300 s → si no, `AUTH_004`.
3. `HMAC-SHA256(secret, f"{timestamp}.{raw_body}")` contra `X-Signature` con `hmac.compare_digest`
   → si no, `AUTH_003`.
4. IP de origen contra `allowed_ips` (`X-Forwarded-For` solo desde proxy de confianza) → `AUTH_005`.
5. Rate limit por cliente y minuto (bitácora) → `RATE_001` con `429` y `Retry-After` *(pendiente)*.
   Con una petición por comprobación el volumen sube: el límite por omisión (120/min) alcanza para
   un reembolso de ~100 comprobaciones por minuto.
6. `request.update_env(user=client.user_id.id)` y ejecutar.

El usuario técnico pertenece a `ferommis_gastos_api.group_integracion`, que implica
`account.group_account_basic` (facturas y líneas de extracto) y `base.group_partner_manager` (alta de
proveedores). Verificar en la fase 4 si la conciliación de `account_accountant` exige algo más.
Sin acceso al backend.

### 8.2 Idempotencia

- **De transporte**: `(client_id, X-Idempotency-Key)` con índice único en `ferommis.api.log`.
  Replay de un POST exitoso devuelve la respuesta almacenada con `X-Idempotent-Replay: true`.
  Un error guarda la bitácora con `idempotency_key` nulo para que el reintento se procese.
- **De negocio**: `external_id` del lote único por compañía; `ferommis_external_ref` único por
  compañía en `ferommis.gastos.voucher` (registro de control de toda comprobación, sea del tipo que sea), en
  `account.move` y en las líneas de depósito; `ferommis_cfdi_uuid` único cuando no es nulo.

Una `IntegrityError` al crear la bitácora se traduce a espera y relectura *(pendiente: hoy
`SRV_001`)*.

### 8.3 Límites de tamaño

Una comprobación trae **a lo más 3 comprobantes**.

- Más de 3 → `VAL_042`.
- Máximo por archivo: **10 MB** (configurable) → `VAL_002`.
- Máximo por petición: **45 MB** (3 × 10 MB en base64 ≈ 40 MB + JSON). Ajustar
  `client_max_body_size` en Nginx; el módulo revisa `Content-Length` antes de leer el cuerpo
  *(pendiente)*.

Ya no hay paginación de lotes.

### 8.4 Comprobantes

- Se decodifican y se validan contra `tamano_bytes`; discrepancia → `VAL_040`.
- El XML se parsea con `lxml` (`resolve_entities=False`, `no_network=True`, `huge_tree=False`) solo
  para verificar UUID y RFC emisor contra lo declarado → `VAL_041`.
- Factura: a la factura. No deducible: al asiento donde quedó el apunte. Depósito: a la línea del
  depósito.
- En la bitácora, `contenido_base64` se sustituye por `"<omitido, N bytes>"`.

---

## 9. Catálogo de errores

| Código | HTTP | Significado |
|---|---|---|
| `AUTH_001` | 401 | API key ausente o desconocida |
| `AUTH_002` | 401 | Cliente inactivo |
| `AUTH_003` | 401 | Firma HMAC inválida |
| `AUTH_004` | 401 | Marca de tiempo fuera de ventana |
| `AUTH_005` | 403 | IP no autorizada |
| `RATE_001` | 429 | Límite de peticiones excedido |
| `VAL_001` | 400 | JSON malformado |
| `VAL_002` | 413 | Petición o archivo excede el tamaño máximo |
| `VAL_003` | 422 | Campo requerido ausente (incluye un ID sin su clave o una clave sin su ID, 5.1.2) |
| `VAL_004` | 422 | Tipo o formato inválido (incluye moneda distinta de MXN e ID que no es entero positivo) |
| `VAL_020` | 422 | `rfc_receptor` no corresponde a la compañía |
| `VAL_021` | 422 | ID de colaborador o de cuenta analítica inexistente |
| `VAL_022` | 422 | Cuenta contable, producto (inexistente o no publicado) o diario no resuelve por su ID, o **la clave no corresponde al ID** (`details[].codigo_odoo`, 5.1.2) |
| `VAL_023` | 422 | Clave de impuesto sin mapeo en Odoo |
| `VAL_024` | 422 | Forma de pago SAT desconocida |
| `VAL_030` | 422 | Los importes de la factura no cuadran con líneas e impuestos |
| `VAL_031` | 422 | La comprobación excede el pendiente del lote, o se intenta cerrar con pendiente |
| `VAL_032` | 409 | UUID fiscal ya registrado |
| `VAL_040` | 422 | Comprobante inconsistente con lo declarado |
| `VAL_041` | 422 | El XML no corresponde al UUID o al RFC declarados |
| `VAL_042` | 422 | Más de 3 comprobantes en una comprobación |
| `NOT_FOUND` | 404 | Lote o comprobación inexistente |
| `BIZ_010` | 409 | Comprobación ya aplicada con otros datos |
| `BIZ_011` | 409 | Lote ya existe con otros datos |
| `BIZ_012` | 409 | Lote cerrado o cancelado: no admite comprobaciones |
| `BIZ_013` | 409 | La comprobación ya pertenece a otro lote |
| `BIZ_014` | 409 | Lote ocupado por otra comprobación; reintentar |
| `SRV_001` | 500 | Error interno (traza en log, al cliente solo el `request_id`) |
| `SRV_002` | 501 | Funcionalidad aún no entregada |

`VAL_031` y `BIZ_012` cubren también el corte (5.8): exceder el saldo deudor, cortar un lote cerrado.

Advertencias (no bloquean): `WRN_010` diferencia de centavos en impuesto, `WRN_030` proveedor creado
automáticamente, `WRN_040` comprobación sin comprobantes, `WRN_050` no deducible con impuestos
(pregunta 4), `WRN_070` comprobación aplicada contra Funcionarios y Empleados porque el lote ya
tuvo corte (informativa), `WRN_080` la cuenta de una línea es distinta de la cuenta de gasto de su
producto (se usa la de DataPixel; 5.1.1).

`BIZ_014` (409): el lote está ocupado por otra comprobación en ese momento (bloqueo, 6.2 paso 2);
reintentar.

> Cambios de contrato respecto a la v2.1 que hay que comunicar a DataPixel: endpoints nuevos (6.1–6.6),
> `VAL_031`, `BIZ_011`, `BIZ_012` y `BIZ_013` con significado nuevo, y `VAL_042` nuevo, `POST /corte` y el campo `aplicacion` en la respuesta de comprobaciones.
> Con la v3.3: `lineas[].producto_codigo` sustituye a `tipo_gasto_codigo` (encabezado y línea),
> `lineas` es obligatorio también en no deducibles y depósitos, desaparece `es_no_deducible`, y
> `GET /catalogos` publica los productos.
> `WRN_020` y `WRN_060` desaparecen.
> Con la v3.5: toda referencia de catálogo es par ID + clave (5.1.2): `journal_id` en el lote y el
> depósito, `analitica_id`, `producto_id`, `cuenta_id` (línea y propina). `GET /catalogos` agrega
> `id` en todas sus listas, la lista `cuentas`, y `cuenta_no_deducibles` pasa de cadena a
> `{id, codigo, nombre}`. La respuesta de `POST/GET /lotes` agrega `journal_id`.
> Con la v3.8: `POST /lotes` exige `colaborador_id` + `colaborador_codigo`; `colaboradores` del
> catálogo agrega `id` y la clave es la que asigna Odoo; la respuesta del lote agrega `colaborador_id`.

---

## 10. Modelos propios

### `ferommis.gastos.batch` — el lote

`external_id` (único por compañía), `client_id`, `company_id`, `collaborator_id`
(`ferommis.collaborator.map`), `journal_id`, `date`, `periodo_inicio`, `periodo_fin`, `description`,
`amount` (positivo), `statement_line_id` (Many2one, única por lote), `state`
(`abierto` / `en_deudor` / `conciliado` / `cerrado` / `cancelado`), `cut_date` y `debtor_line_id`
(apunte 107.01.001 del corte), `amount_checked` y `amount_pending` (calculados: antes del corte,
saldo de la transitoria de la línea; después, residual de `debtor_line_id`), `move_ids` (facturas),
`liquidation_move_ids` (asientos `DEUD`), `voucher_line_ids` (apuntes de no deducible),
`deposit_line_ids` (líneas de depósito), `log_ids`.
Hereda `mail.thread`.

Configuración nueva en ajustes: cuenta de funcionarios y empleados (107.01.001, id 2994 en
FEROMMIS; tipo `asset_receivable`, conciliable), diario de liquidación (`DEUD`, id 113) y cuenta de
no deducibles (601.83.001, id 3267): la única cuenta de los productos `no_deducible`, contra la que
se valida el par `cuenta_id` + `cuenta_codigo`, y la de propinas sin cuenta.

El rollback de una comprobación rechazada no toca el lote, que ya existe; por eso el rechazo puede
anotarse en su chatter después del rollback, como hoy se hace con la bitácora de errores.

### `ferommis.gastos.voucher` — la comprobación

Registro de control de cada comprobación aplicada (fase 5): `external_id` (único por compañía),
`batch_id`, `kind` (`factura` / `no_deducible` / `deposito`), `amount`, `date`, `payload_hash` (huella
de 5.7), `move_id` (factura; asiento del lote en no deducible; asiento del depósito), `move_line_ids`
(apuntes de no deducible o el 107.01.001 del lote) y `statement_line_id` (línea del depósito). La
idempotencia de negocio (5.7) se resuelve contra él y alimenta el detalle del lote (6.3). Pestaña
"Comprobaciones" en la ficha del lote.

### `ferommis.collaborator.map`

`codigo` (lo asigna Odoo al crear, secuencia `ferommis.collaborator.map` → `COL-0001`…; solo lectura en
la vista; único por compañía), `nombre`, **`partner_id`** (contacto del colaborador, para la línea),
`analytic_account_id` (analítica por omisión), `company_id`, `active`. Los campos de fondo de efectivo
(`cash_account_id`, `cash_journal_id`) quedan sin uso en la v3.

### `product.template` (extensión): el catálogo

`ferommis_codigo` (char) y `ferommis_behavior` (`gasto` /
`no_deducible` / `retorno`, por omisión `gasto`); ver 5.1.1. Restricciones:

- Aplican solo a los publicados (`can_be_expensed` + clave). `can_be_expensed` ya enciende
  `purchase_ok` (lo calcula `hr_expense`). No se exige tipo servicio: varios de los usados son
  consumibles, como `ISH`.
- `ferommis_codigo` único por compañía (`models.UniqueIndex` parcial con
  `COALESCE(company_id, 0)`, porque los productos compartidos tienen compañía nula).
- `gasto` y `no_deducible` exigen cuenta de gasto **explícita**, del producto o de su categoría.
  No basta `_get_product_accounts()`: cae al final en la cuenta de gastos de la compañía (601.84.001
  en FEROMMIS) y un producto sin cuenta propia terminaría ahí sin que nadie lo decidiera. `retorno`
  no la usa.
- `no_deducible` exige que su cuenta de gasto sea la de no deducibles de ajustes (601.83.001).
- A lo más un producto `retorno` con `can_be_expensed` por compañía.

Los campos se editan en la ficha del producto (pestaña Compra) por el grupo de administración del
módulo. Hay una vista de lista "Catálogo DataPixel" con los que tienen `can_be_expensed`.

### `ferommis.expense.type.map` (se retira)

Lo sustituyen los productos. El módulo no está en producción, así que no hay datos que migrar: el
modelo, sus vistas, sus reglas de acceso y su menú se eliminan en la fase 3.

### `ferommis.tax.map`, `ferommis.api.client`, `ferommis.api.log`

Sin cambios respecto a la v2.1: `clave` + `tasa` → `tax_id` (ISH sin impuesto); credenciales con hash, secreto HMAC
restringido a `base.group_system`, IPs, rate limit; bitácora inmutable con índice único parcial
`(client_id, idempotency_key)` y purga a 24 meses.

### Extensiones

- `account.move`: `ferommis_external_ref`, `ferommis_cfdi_uuid`, `ferommis_batch_id`,
  `ferommis_comprobado_at`, `ferommis_collaborator_code`, `ferommis_non_deductible`, con
  `models.UniqueIndex` parcial por compañía. (`ferommis_payment_method` queda sin uso.)
- `account.move.line`: `ferommis_external_ref` y `ferommis_voucher_id` en los apuntes que agrega una
  comprobación sin factura (no deducible, 107.01.001 del depósito). **No es único**: un no deducible trae
  varias líneas; la unicidad la da `ferommis.gastos.voucher`. `_get_aml_values` se extiende para que
  esos campos y el producto sobrevivan cuando `account_accountant` recrea los apuntes de la línea (V9).
- `account.bank.statement.line`: `ferommis_external_ref` (external_id del lote, o de la comprobación
  en las líneas de depósito), `ferommis_batch_id`, `ferommis_line_kind` (`lote` / `deposito`).
  Las líneas con `ferommis_batch_id` se excluyen del cron de autoconciliación (V11).
- `res.partner`: `ferommis_created_by_integration`.

---

## 11. Criterios de aceptación

Cada punto, un test.

**Autenticación e idempotencia de transporte**
1. Sin `X-API-Key` → 401 `AUTH_001`.
2. Firma con secreto distinto → 401 `AUTH_003`.
3. Timestamp de hace 10 min → 401 `AUTH_004`.
4. Misma comprobación con la misma `X-Idempotency-Key` dos veces → una sola factura; segunda
   respuesta con `X-Idempotent-Replay: true`.
5. Misma comprobación con clave **distinta** → una sola factura; responde 200 con la existente.

**Lote**
6. `POST /lotes` → línea de extracto en BAJIO por −importe, contacto = colaborador, todo el importe en
   la transitoria; lote `abierto`, pendiente = importe.
7. Mismo lote reenviado idéntico → 200 con el existente; con otro importe o diario → `BIZ_011`.
8. `colaborador_id` inexistente → `VAL_021`; su clave no corresponde → `VAL_022`; mapeo nuevo sin
   clave → Odoo asigna `COL-NNNN`; diario inexistente o de compras → `VAL_022`; nada se crea.
   `journal_id` sin `journal_code` (o al revés) → `VAL_003`; ID no entero → `VAL_004`; clave que no
   corresponde al ID → `VAL_022` con `codigo_odoo` (5.1.2).
9. La línea de un lote abierto no la toca el cron de autoconciliación.

**Comprobación con CFDI**
10. Factura contabilizada con proveedor por RFC, analítica de `analitica_id` al 100 %, XML y PDF
    adjuntos; su cuenta por pagar queda conciliada contra la línea y el pendiente baja en su
    `amount_total`.
11. Sin `analitica_id`/`analitica_codigo` → analítica del colaborador. `producto_id` o `analitica_id`
    con una clave que no le corresponde → `VAL_022` con todos los pares fallidos juntos.
12. Cada línea toma producto y cuenta del producto; la línea `impuesto_local` con el producto `ISH` va
    a 602.49.012 sin impuestos; sin `lineas` → `VAL_003`.
13. Propina sin cuenta → no deducibles; retenciones → `amount_total` neto correcto.
14. Diferencia de $0.01 → `WRN_010`; de $5.00 → `VAL_030`.
15. UUID ya registrado → `VAL_032`.

**Comprobación de no deducible y de depósito**
16. Sin `uuid_fiscal` y dos líneas de productos `no_deducible` → dos apuntes a la cuenta de cada
    producto en el asiento del lote, con analítica y contacto del colaborador, sin factura; la foto
    queda adjunta; el pendiente baja en la suma.
34. Producto `retorno` antes del corte → línea BAJIO +importe con fecha del depósito, contacto
    colaborador, 107.01.001 conciliado contra un apunte 107.01.001 del lote; pendiente baja; ficha
    adjunta a la línea del depósito.
35. Producto `retorno` después del corte → su 107.01.001 concilia `debtor_line_id`; sin asiento `DEUD`.
36. Producto inexistente o sin `can_be_expensed` → `VAL_022`; producto `gasto` sin `uuid_fiscal` → `VAL_003`;
    `retorno` con otras líneas o en una comprobación con CFDI → `VAL_004`.
40. Línea con cuenta distinta de la del producto → la factura usa la cuenta enviada y responde
    `WRN_080`; sin `cuenta_id`/`cuenta_codigo` → `VAL_003`.
41. `datos_adicionales` → segundo renglón de la etiqueta de cada línea de concepto (no en ISH ni
    propina); objeto anidado o más de 500 caracteres → `VAL_004`.
42. El XML queda como CFDI recibido: `l10n_mx_edi_cfdi_uuid` de la factura = `uuid_fiscal`. Factura
    sin XML → `VAL_003`. UUID ya capturado a mano en Odoo → `VAL_032`.
43. Gasolina: base gravada con `IVA16` y parte no objeto con `NO_OBJETO`, mismo producto y cuenta →
    subtotal = concepto del CFDI, IVA = el del XML; la línea con vehículo lo lleva en `vehicle_id` y
    genera su servicio de flotilla; vehículo con clave que no corresponde → `VAL_022`.
37. Comprobación con CFDI con una línea de producto `no_deducible` → esa línea de la factura a
    601.83.001 y `WRN_050`.

**Catálogo**
38. `GET /catalogos` lista solo los productos publicados, con `id` (de `product.product`), clave,
    comportamiento y cuenta `{id, codigo, nombre}`; con `?desde=` incluye los que lo perdieron como
    `activo: false`. Analíticas, diarios, cuentas, cuenta de no deducibles y analítica del
    colaborador traen su `id`.
39. Publicar un producto con clave repetida, (`gasto`/`no_deducible`) sin cuenta de gasto explícita,
    o `no_deducible` con otra cuenta que la de no deducibles, o un segundo `retorno` → error al
    guardar. Un producto con `can_be_expensed` y sin clave no se publica ni se valida.

**Pendiente, atomicidad y concurrencia**
17. Comprobación mayor que el pendiente → `VAL_031`; no se crea factura, adjunto ni apunte.
18. Fallo simulado al conciliar → no queda factura ni adjuntos; el pendiente no cambia.
19. Dos comprobaciones simultáneas del mismo lote que juntas exceden el pendiente → una entra y la
    otra recibe `VAL_031` (o reintento), nunca las dos.
20. La comprobación que deja el pendiente en 0 → línea `is_reconciled`, lote `conciliado`.

**Corte de mes**
28. Corte de un lote con pendiente 14,830.39 → la línea queda `is_reconciled`; apunte 107.01.001 por
    14,830.39 con contacto colaborador; lote `en_deudor`. Segundo corte → sin cambios.
29. Comprobación con CFDI a lote `en_deudor` → factura + asiento `DEUD` con fecha de recepción; el
    201 del `DEUD` concilia la factura (pagada) y el 107 concilia parcialmente `debtor_line_id`;
    el asiento de la línea no cambia.
30. Comprobación de no deducible a lote `en_deudor` → asiento `DEUD` 601.83.001 / 107.01.001 conciliado.
31. Comprobación que excede el residual del deudor → `VAL_031`, nada se escribe.
32. Las comprobaciones que dejan el residual en 0 → lote `conciliado`; cierre permitido.
33. Solo `POST /corte` corta: no existe cron ni botón de corte.

**Comprobantes**
21. 4 comprobantes → `VAL_042`. 22. XML con otro UUID → `VAL_041`. 23. La bitácora no guarda base64.

**Cierre y reenvíos**
24. Cierre con pendiente 0 → `cerrado`; con pendiente → `VAL_031`.
25. Comprobación a lote cerrado → `BIZ_012`; comprobación de otro lote → `BIZ_013`;
    comprobación aplicada que llega modificada → `BIZ_010`.

**Reversión**
26. Revertir una comprobación con CFDI → desconciliada, nota de crédito conciliada contra la factura,
    pendiente sube. No deducible → el apunte desaparece de la línea y el pendiente sube.

**UAT**
27. Reproducir en la copia el reembolso 24631 (8 facturas + 1,499.25 de no deducible): el asiento de la
    línea resultante es igual al capturado a mano (mismas cuentas, importes, contactos, analíticas).

---

## 12. Testing

**Base de trabajo: `ferommis261120`, siempre en copia.** La copia vigente es
`ferommis261120_gastos` (pg_dump, crons desactivados, sin filestore). Una compañía (id 1, FEROMMIS,
RFC `FER110504SA0`), compras `FACTU` (id 2), banco `BAJIO` (liquidez 102.01.003, transitoria cuenta
41 = 102.01.01, compartida por todos los bancos), 601.83.001 (id 3267), IVA 16 % de compras (id 10).
Cuentas analíticas por colaborador con código (`030313` Angel Favela, `030318` Leopoldo Navarro,
`040102` Alejandro Bernal…), repartidas en varios planes.

```bash
docker run --rm --add-host=host.docker.internal:host-gateway -v "$HOME/odoo:/home/odoo/odoo" \
  odoo_pc:19.0 python3 /home/odoo/odoo/19.0/src/odoo/odoo-bin \
  --config=/home/odoo/odoo/19.0/conf/odoo-docker.conf -d ferommis261120_gastos \
  -u ferommis_gastos_api --test-tags /ferommis_gastos_api --stop-after-init --http-port=8099
```

Los tests HTTP llaman `self.authenticate(None, None)` en `setUp` (el `dbfilter` de desarrollo deja
varias bases).

Fixtures: los 13 reembolsos analizados (1.1) son la referencia. Para la UAT se extraen de
`ferommis261120` las facturas del reembolso 24631 como payloads de comprobación (sin datos
personales de más) y se reproducen contra un lote nuevo en la copia.

---

## 13. Plan de fases

| Fase | Contenido | Cierra con |
|---|---|---|
| **1** | Esqueleto, seguridad, modelos de mapeo, vistas | ✅ Hecho (v2.1) |
| **2** | Autenticación, idempotencia de transporte, bitácora, `/salud`, `/catalogos` | ✅ Hecho (v2.1); criterios 1–3 |
| **3** | ✅ Hecho (30/12/2026; ajustada a la v3.5 el 31/12/2026: par ID + clave en el lote e IDs en el catálogo). Lote: modelo v3, `partner_id` en colaborador, `POST/GET /lotes`, línea de extracto, exclusión del cron (V11). **Catálogo de productos** (campos en `product.template`, `GET /catalogos` nuevo, retiro de `ferommis.expense.type.map`), para que DataPixel lo integre mientras se construye lo demás | Criterios 6–9, 38–39 |
| **4** | ✅ Hecho (31/12/2026). Comprobación con CFDI (v3.6: cuenta obligatoria, `WRN_080`, `datos_adicionales`, CFDI recibido): resolución por par ID + clave (`ReferenceResolver`, 5.1.2), factura (reusar `bill_builder`), adjuntos (máx. 3), conciliación contra la línea (V3/V12), bloqueo del lote, pendiente | Criterios 4, 5, 10–15, 17–18, 20–23, 40–43 (19: bloqueo implementado, sin prueba automática) |
| **5** | ✅ Hecho (31/12/2026). Comprobaciones de no deducible y de depósito antes del corte, decididas por el comportamiento del producto (V9); registro `ferommis.gastos.voucher` | Criterios 16, 34, 36, 37 (35 pasa a la fase 6: depende del corte) |
| **6** | Cierre, reenvíos e idempotencia de negocio; **corte de mes y liquidación contra 107.01.001** (V13) | Criterios 24–25, 28–33 |
| **7** | Reversión de comprobaciones y cancelación de lote (V4, V10; preguntas 6 y 17) | Criterio 26 |
| **8** | `doc/openapi.yaml`, Postman, UAT sobre el reembolso 24631 y un periodo real con DataPixel | Criterio 27 |
| **9** | Despliegue (dbfilter, Nginx), acompañamiento, capacitación | Producción |

---

## 14. Verificaciones obligatorias contra el código de Odoo 19

| # | Qué verificar | Fase | Resultado |
|---|---|---|---|
| **V1** | `request.make_json_response` | 2 | ✅ `make_json_response(data, headers=None, cookies=None, status=200)`. |
| **V2** | Apuntes de `account.bank.statement.line` | 3 | ✅ `_prepare_move_line_default_vals()`: liquidez a `journal_id.default_account_id`, contrapartida a `journal_id.suspense_account_id`. `_seek_for_lines()` → `(liquidity, suspense, other)`. El pendiente del lote es el saldo de `suspense`. |
| **V3** | Conciliar la línea contra un apunte existente | 4 | ✅ `account_accountant`: `account.bank.statement.line.set_line_bank_statement_line(move_lines_ids)` reemplaza transitoria por las líneas dadas y concilia. |
| **V4** | Reversión de factura | 7 | ✅ `account.move._reverse_moves(default_values_list=None, cancel=False)`; `cancel=True` concilia contra la original. |
| **V5** | Forzar el importe de un impuesto | 4 | ✅ Vía estándar de la pantalla: editar `account.move.tax_totals` por grupo de impuestos; su inverso (`_inverse_tax_totals`) ajusta la línea de impuesto y la cuenta por pagar, y contabilizar no lo recalcula. Caso real: CAFE SIRENA 114.66 × 16 % = 18.3456, CFDI 18.34, Odoo 18.35; contabilidad lo corrigió a mano en `FACTU/2026/09/0397`. Dentro de la tolerancia se fuerza al CFDI con `WRN_010`; fuera, `VAL_030`. |
| **V6** | Campo de forma de pago SAT | 4 | ✅ `l10n_mx_edi_payment_method_id` → `l10n_mx_edi.payment.method` por `code`; en `l10n_mx_edi`. Computado: manda el del proveedor. |
| **V7** | `analytic_distribution` | 4 | ✅ `{"<id>": 100.0}` con llave cadena; varios planes con `"id1,id2"`. |
| **V8** | ¿`l10n_mx` basta? | 1 | ✅ No: `l10n_mx_edi` en `depends`. |
| **V9** | Agregar a la línea del lote un apunte **parcial** a 601.83.001 (no deducible, o 107.01.001 de un depósito), dejando el resto en la transitoria | 5 | ✅ `edit_reconcile_line(suspense_id, {account_id, balance, amount_currency, name, partner_id, analytic_distribution, product_id, …})` sobre la transitoria: es la vía pública del widget; arma el apunte con `_get_aml_values(**record_data)` y recrea la transitoria por el resto. Probado en la copia (5,000 → 1,250 + 249.25 no deducible, 2,235 depósito, 1,265.75 → 0, línea `is_reconciled`). Dos cuidados: (1) al editar, `account_accountant` **recrea las líneas de base** del asiento con `_get_aml_values`, que solo copia un juego fijo de campos: el módulo lo extiende para conservar producto y `ferommis_*`; (2) el contacto de la transitoria recreada se regresa al colaborador. No se usa `set_account_bank_statement_line`, que crea reglas de conciliación automática. |
| **V10** | Quitar una factura conciliada de la línea | 7 | 🟡 `delete_reconciled_line(move_line_ids)`: desconcilia, quita el apunte y regresa el importe a la transitoria. Confirmar que no exige permisos de revisión (`checked`) con el usuario técnico. |
| **V11** | Excluir las líneas de lote del cron de autoconciliación | 3 | ✅ `_try_auto_reconcile_statement_lines` es el punto común del cron, de `create` con `auto_statement_processing` y de la asignación de contacto en el widget. Se sobrescribe: las líneas con `ferommis_batch_id` se marcan con `cron_last_check` (para que el cron no las repita) y no pasan a `super()`. Probado con una factura del colaborador por el mismo importe. |
| **V13** | Corte: reclasificar la transitoria completa a 107.01.001 en una línea ya conciliada en parte, y hacerlo en un mes ya transcurrido | 6 | ⏳ `set_account_bank_statement_line(aml_id, account_id)` cambia la cuenta de toda la transitoria y llama `_post_matching_done_confirmation()`. Confirmar: que fija el contacto del colaborador en el apunte, que respeta la fecha de bloqueo (si el mes ya tiene `fiscalyear_lock_date`/`sale_lock_date`, el corte falla: debe hacerse antes del bloqueo) y que el cron de autoconciliación no vuelve a tocar la línea. |
| **V12** | `set_line_bank_statement_line` con una sola factura menor que el pendiente | 4 | ✅ Revisado el código: la línea del lote es de salida (`company_amount` < 0) y el parcial solo se calcula si el saldo abierto pasa a positivo, o sea si la factura excede el pendiente. Con importe ≤ pendiente concilia la factura completa y recrea la transitoria por el resto (`_get_counterpart_aml`, sin contacto: Odoo le pone el del proveedor; el módulo lo regresa al colaborador). El rechazo por exceso (`VAL_031`) se hace **antes** de llamarlo. |
| **V14** | Registrar el XML de una factura de proveedor como CFDI | 4 | ✅ `l10n_mx_edi`: al importar un XML crea `l10n_mx_edi.document` con `state='invoice_received'`, `sat_state='not_defined'` y el adjunto; de ahí se calculan `l10n_mx_edi_cfdi_attachment_id` y `l10n_mx_edi_cfdi_uuid`. El módulo crea el mismo documento sin pasar por el importador (que rellenaría las líneas desde el XML). |

---

## 15. Preguntas abiertas

| # | Pregunta | Para | Bloquea |
|---|---|---|---|
| 1 | ~~Analítica por colaborador~~ Resuelta: existe (ej. `030313`) y la comprobación trae `analitica_id` + `analitica_codigo`, tomados de `GET /catalogos` (5.1.2). | DataPixel | Fase 4 |
| 2 | ~~Tamaño de lote~~ Resuelta: máx. 3 archivos por comprobación. ¿Peso típico de un PDF y una foto? Confirma el límite de 10 MB. | DataPixel | Fase 4 |
| 3 | ~~Mapeo de tipos de gasto~~ Resuelta con la 23: el catálogo son los productos de Odoo; contabilidad publica uno nuevo y DataPixel lo toma de `/catalogos`. | — | — |
| 4 | Gasto no deducible **con** CFDI: ¿el IVA también va a 601.83.001 o se mantiene acreditable? | Contabilidad FEROMMIS | Fase 4 |
| 5 | ~~IEPS en combustible~~ Resuelta (31/12/2026): base gravada + parte no objeto (`NO_OBJETO`), mismo producto; sin impuesto IEPS (5.3.3). | Contabilidad FEROMMIS | Fase 4 |
| 6 | Comprobación ya aplicada que se corrige o se borra en DataPixel: ¿nota de crédito automática o corrección manual? | Contabilidad FEROMMIS | Fase 7 |
| 8 | Diferencias de centavos entre el importe del lote y lo comprobado al cierre, y el `ajuste_edc`: ¿a qué cuenta? | Contabilidad FEROMMIS | Fase 6 |
| 9 | ~~Cuenta de no deducibles~~ Resuelta: varios productos, una sola cuenta (601.83.001) que también viene en la comprobación y se valida (5.1.1). ¿Hay tope por comprobación? | Contabilidad FEROMMIS | Fase 5 |
| 10 | ¿DataPixel puede firmar HMAC-SHA256 sobre el cuerpo? | DataPixel | Fase 3 |
| 13 | ¿Todos los lotes son reembolsos por BAJIO, o también habrá lotes de tarjeta (diario `TC`, diarios por colaborador `RAUL`, `ZENON`…)? Si hay tarjeta, ¿el importe del lote es el cargo del estado de cuenta? | Contabilidad FEROMMIS + DataPixel | Fase 3 |
| 14 | `hr_expense` está instalado y el módulo depende de él por `can_be_expensed`. ¿Se usan los gastos de empleados? Si convive, evitar que un gasto entre por los dos caminos. | Contabilidad FEROMMIS | Fase 4 |
| 15 | `dbfilter` de la instancia que expondrá la API en el servidor del cliente: debe resolver solo a `ferommis19`. | PC Systems (infra) | Fase 9 |
| 16 | ¿El lote se abre **cuando ya se hizo la transferencia** (fecha real del banco) o antes? Si BAJIO se llegara a importar desde el estado de cuenta, la línea del lote duplicaría el movimiento. Hoy las líneas de BAJIO se capturan a mano. | Contabilidad FEROMMIS | Fase 3 |
| 17 | ¿Se puede cancelar un lote (reembolso que no se pagó)? ¿Con comprobaciones ya aplicadas, qué pasa con ellas? | Ambos | Fase 7 |
| 18 | ¿El importe del lote puede cambiar después de abierto (un gasto más que se aprobó tarde)? Hoy la respuesta de la spec es no: se abre otro lote. | Ambos | Fase 3 |

| 19 | ~~¿Quién dispara el corte?~~ Resuelta: DataPixel, con `POST /corte`. Sin cron ni botón. | — | — |
| 20 | ~~Saldo no comprobado~~ Resuelta: el colaborador manda la ficha de depósito como comprobación, identificada por producto (5.4.1). | — | — |
| 23 | ~~Productos de la comprobación~~ Resuelta: cada línea de la comprobación trae un producto de Odoo y será la línea de la factura; Odoo publica el catálogo para DataPixel (5.1.1, 6.7). | — | — |
| 24 | ~~Identificación del depósito~~ Resuelta: la comprobación trae el producto `RETORNO DE EFECTIVO` (comportamiento `retorno`). Los retornos ajenos a reembolsos siguen manuales (5.4.1). | — | — |
| 25 | Un depósito con fecha de un mes ya cerrado (depositó el 29-nov, la comprobación llega el 3-dic después del corte): la línea lleva la fecha real del banco. Si el mes ya está bloqueado en Odoo, ¿se rechaza o se fecha en el mes abierto? Sin caso conocido; preguntada a contabilidad el 30/12/2026. Mientras no haya respuesta, se rechaza con el error de Odoo por fecha de bloqueo (`VAL_004` con el mensaje). | Contabilidad FEROMMIS | Fase 5 |
| 26 | ~~Productos publicados~~ Resuelta: solo los que tienen `can_be_expensed` (acuerdo; hoy todos en Falso). Los no deducibles pueden ser varios productos con la misma cuenta, que viene en la comprobación. Pendiente para contabilidad: (a) asignar `ferommis_codigo` a cada uno; (b) apagar los 7 que ya traen `can_be_expensed` sin ser de reembolso: los de `hr_expense` por omisión (Meals, Travel & Accommodation, Mileage, Gifts, Communication, Expenses) y PHEROCON PEW KITS 2.0; (c) revisar los dudosos de 15.1; (d) crear los no deducibles y `RETORNO DE EFECTIVO`; (e) **los productos deben corresponder a los tipos de gasto de DataPixel** (31/12/2026: los define contabilidad). Ej.: DataPixel captura "Alimentos de operación" a 601.84.007, que hoy se registra con GASTOS DE VIAJE OPERACION, mientras ALIMENTOS 16% OK va a 602.49.001: DataPixel distingue operación y administración desde el tipo. | Contabilidad FEROMMIS | Fase 3 (carga), 5 (no deducible y retorno) |
| 21 | Fecha contable de lo que llega después del corte: la spec usa la fecha de recepción. ¿O el primer día del mes abierto? | Contabilidad FEROMMIS | Fase 6 |
| 27 | Líneas `descuento_global` (estructura de DataPixel v1.0): ¿se usan? En el CFDI 4.0 el descuento va por concepto (`lineas[].descuento`, soportado). Hasta saberlo, `tipo = descuento_global` → `VAL_004`. | DataPixel | Fase 4 |
| 22 | Los abonos a 107.01.001 de hoy no se concilian contra el reembolso. La integración sí lo hará (traza por lote). ¿Contabilidad está de acuerdo, y se concilian también los históricos? (Los históricos quedan fuera de alcance.) | Contabilidad FEROMMIS | Fase 6 |

Las preguntas 7, 11 y 12 de la v2.1 (ciclo de efectivo) quedan fuera con la v3.

### 15.1 `can_be_expensed` en la copia de pruebas

En `ferommis261120_gastos` (30/12/2026) se encendió `can_be_expensed` en los **43 productos usados en
facturas conciliadas contra reembolsos de BAJIO** (`payment_ref` con "REEMBOLSO"). En producción
todos siguen en Falso; contabilidad debe hacer la carga real (pregunta 26).

Sin problema (cuenta de gasto propia, uso frecuente): `GASTOS DE VIAJE SI OK` 601.84.008,
`COMBUSTIBLE OK` 601.48.001, `MANTENIMIENTO DE VEHICULOS OK` 601.56.001, `GASTOS DE VIAJE
OPERACION` 601.84.007, `ATENCION A CLIENTES OK` 601.84.001, `CASETAS OK` 602.49.002, `OTROS GASTOS
AL 16%` (952) 601.84.001, `HOSPEDAJE OK` y `HOSPEDAJE 8% OK` 602.49.003, `BOLETO DE AVION OK`
602.49.005, `TAXI OK` 602.49.007, `BOLETO DE AUTOBUS OK` 602.49.008, `COMBUSTIBLES DE VIAJE OK`
602.49.009, `ESTACIONAMIENTO VIAJE OK` 602.49.010, `ISH` 602.49.012, `TELEFONO E INTERNET OK`,
`JUNTAS DE TRABAJO OK`, `MATERIALES AL 16%`, `OTROS GASTOS AL 0%`, `GASTOS DE OFICINA`,
`PAQUETERIA OK`, `MANTENIMIENTO DE OFICINA OK`, `VERIFICACION VEHICULAR`, `PLACAS Y TENENCIAS OK`.

Dudosos, a revisar con contabilidad:

| Motivo | Productos |
|---|---|
| **Sin cuenta propia: caen a la de su categoría, 501.01.002** (costo), aunque en las facturas reales se cambió a mano la cuenta de la línea | `OTROS GASTOS AL 16%` (953, duplicado consumible), `FLETES`, `Flete Entrega a Domicilio`, `Costo por ajuste de combustible`, `TELEFONO E INTERNET` (1060), `[BOLETO DE AVION] BOLETO DE AVION` (1065), `GASTOS DE VIAJE OK` (1083), `PREDIAL`, `no dedu`, `LAVADO` |
| Sin cuenta de gasto en ningún lado | `SERVICIOS DE FACTURACION/ VENTAS ACTIVOS` |
| Cuenta de balance, no de gasto | `FLETE IMPORTACION` (115.01.002) |
| Parecen gastos de proveedor, no de colaborador | `FLETE 16% Y RET OKEY`, `CFE`, `MARKETING`, `PUBLICIDAD OK`, `FLETE COMPRA NACIONAL`, `CAPACITACION Y ADIESTRAMIENTO`, `MOBILIARIO Y EQUIPO DE OFICINA OK` |

Con la restricción de 10, los que no tienen cuenta de gasto no se pueden dejar con
`can_be_expensed` una vez instalada la fase 3: la carga de datos de la fase 3 debe apagarlos o
asignarles cuenta antes.

---

## 16. Fuera de alcance

No implementar sin autorización explícita:

- Validación del estatus del CFDI ante el SAT.
- Motor de conciliación o heurísticas de emparejamiento.
- Importación de archivos bancarios.
- Timbrado o emisión de CFDI.
- Migración de periodos históricos.
- Flujos de tarjeta corporativa y ciclo de efectivo (hasta respuesta a la pregunta 13).
- Cualquier escritura de Odoo hacia DataPixel más allá de la respuesta del endpoint.

---

## 17. Estado del código contra esta spec (31/12/2026)

**Ajuste v3.8** (31/12/2026, versión 19.0.5.1.0, **92 tests en verde**): clave automática del
colaborador (`data/ir_sequence.xml`, `create`), `id` en `colaboradores` del catálogo, par
`colaborador_id` + `colaborador_codigo` en `POST /lotes` resuelto con `ReferenceResolver`, `BIZ_011`
compara `colaborador_id`, la respuesta del lote trae `colaborador_id`.

**Fase 5 entregada** (31/12/2026, versión 19.0.5.0.0, **89 tests en verde**; se suma
`test_voucher_kinds`). Prueba de humo en la copia (rollback): lote de 5,000.00 en BAJIO para Leopoldo
Navarro (analítica 030318) → no deducible de 1,499.25 en dos líneas (casetas 1,250.00 con su
descripción, propinas 249.25; etiqueta con datos adicionales, analítica y contacto del colaborador,
producto en cada apunte) → depósito de 2,235.00 (`BAJIO/2026/01298` "RETORNO DE EFECTIVO LEOPOLDO
NAVARRO 20/11/2026 Ficha 004417", 102.01.003 / 107.01.001, conciliado contra el 107.01.001 del lote)
→ no deducible de 1,265.75 sin analítica (toma la del colaborador) → pendiente 0, línea `is_reconciled`,
lote `conciliado`. Foto y ficha adjuntas a sus asientos.

Entregado en la fase 5:

- `ferommis.gastos.voucher` (10): registro de toda comprobación; la idempotencia (200 / `BIZ_010` /
  `BIZ_013`) ya no busca en `account.move` sino aquí, para los tres tipos.
- No deducible (5.4): solo líneas `concepto` sin impuestos (`VAL_004`), `importe` del encabezado =
  suma (`VAL_030`), cuenta = la de no deducibles (`VAL_022`), pendiente (`VAL_031`); un apunte por línea
  con `Reconciler.add_line` (V9); etiqueta = `descripcion`, si no `concepto`, si no el producto, más
  `datos_adicionales`; adjuntos al asiento del lote. Respuesta con `move_line_ids`.
- Depósito (5.4.1): diario opcional por par (por omisión el del lote; banco/efectivo con transitoria),
  `importe` = el de la línea, cuenta de funcionarios y empleados en ajustes (falta o no conciliable →
  `VAL_022`), línea +importe con `ferommis_line_kind = deposito` fuera de la autoconciliación, su
  transitoria completa a 107.01.001, apunte 107.01.001 en el lote y conciliación entre ambos;
  adjuntos al asiento del depósito. Respuesta con `statement_line_id`.
- Fecha de bloqueo: un `UserError` de Odoo al escribir se responde `VAL_004` con el mensaje
  (provisional, pregunta 25).
- `GET /lotes/{lote}` lista las comprobaciones de los tres tipos.
- Ajustes: cuenta de funcionarios y empleados (`ferommis_gastos_api.debtor_account_id`).

Pendiente de la fase 5 para la 6: lote `en_deudor` sigue respondiendo `SRV_002` (criterio 35 y los
asientos `DEUD`). Datos: en la copia aún no existen los productos de no deducible ni `RETORNO DE
EFECTIVO` (pregunta 26 d); la prueba de humo los creó y los deshizo.

**Ajuste v3.7** (31/12/2026, versión 19.0.4.1.0, **81 tests en verde**): clave `NO_OBJETO`, par
`vehiculo_id` + `vehiculo_codigo` en las líneas, `vehiculos` en el catálogo, `depends` + `account_fleet`
y accesos de flotilla para el grupo de integración. Prueba de humo con la factura ARCO de Aracely
Villegas (UUID ficticio, rollback): 601.48.001 706.29 con IVA y vehículo UL-29-492, 601.48.001 20.70
"No objeto de impuesto", 119.01.001 113.01, 201.01.001 840.00, un servicio de flotilla; con el UUID real
→ `VAL_032` (`FACTU/2026/09/0156`).

**Fase 4 entregada** sobre la v3.6 (31/12/2026). Versión del módulo 19.0.4.0.0, **79 tests en verde**
(se suman `test_voucher_service` y `test_api_comprobaciones`). Prueba de humo en la copia con datos
reales (rollback): lote de 1,833.02 en BAJIO para Alberto Peña (analítica id 65) y la factura de CAFE
SIRENA de la pantalla de DataPixel (5.3.2) con un UUID ficticio → `FACTU` 601.84.007 114.66 / 119.01.001
18.34 / 201.01.001 133.00, **igual que la captura manual** `FACTU/2026/09/0397`; pagada contra la línea
del lote, transitoria 1,700.02 con contacto el colaborador, folio fiscal de Odoo registrado, forma de
pago 28. El mismo envío con el UUID real responde `VAL_032` (ya capturada a mano).

Entregado en la fase 4:

- `POST /lotes/{lote}/comprobaciones` con CFDI (`services/voucher_service.py`): bloqueo del lote
  (`BIZ_014`), idempotencia de negocio por huella (`ferommis_payload_hash` en `account.move`: 200 /
  `BIZ_010` / `BIZ_013`), resolución de catálogos por par ID + clave con todos los problemas juntos,
  tipo por productos (no deducible y depósito → `SRV_002` hasta la fase 5; lote `en_deudor` → `SRV_002`
  hasta la fase 6), pendiente (`VAL_031`, antes y después de crear la factura), estado `conciliado` al
  llegar a 0.
- `bill_builder.py` reescrito: aritmética de 5.6, receptor, UUID contra la API y contra capturas
  manuales, cuenta de DataPixel con `WRN_080`, `datos_adicionales` en la etiqueta, propina, ajuste,
  impuestos forzados al CFDI (V5), importe por línea y segunda barrera.
- `attachment_store.py`: verificación previa (máx. 3, base64, tamaño, XML contra UUID y RFC, XML
  obligatorio) y registro del XML como CFDI recibido (V14).
- `reconciler.py`: `set_line_bank_statement_line` con la cuenta por pagar (V3/V12), verificación del
  pendiente resultante y contacto del colaborador en la transitoria recreada.
- `schemas.validate_voucher()`, `extra_data_label()`, `payload_hash()`; `errors.py` al día (`VAL_042`,
  `BIZ_014`, mensajes v3).

Sin prueba automática: el criterio 19 (concurrencia). El bloqueo usa `lock_for_update()`; probarlo exige
dos transacciones con datos confirmados, fuera del alcance de las pruebas de Odoo.

**Fase 3 entregada** sobre la v3.4 y **ajustada a la v3.5** el 31/12/2026. Instala en
`ferommis261120_gastos` (versión del módulo 19.0.3.1.0) con **48 tests en verde** (`test_auth`,
`test_schemas`, `test_lot_service`, `test_api_lotes`). Prueba de humo en la copia: un lote sobre BAJIO con el colaborador de la
analítica 030318 dejó 102.01.003 abono / 102.01.01 cargo por 22,265.35 con contacto el colaborador,
y la autoconciliación no lo tocó (se hizo rollback).

Entregado en la fase 3:

- `ferommis.gastos.batch` v3 (estados `abierto` / `en_deudor` / `conciliado` / `cerrado` /
  `cancelado`, `statement_line_id` único, pendiente y comprobado calculados, `cut_date` y
  `debtor_line_id` listos para la fase 6).
- `ferommis.collaborator.map` con `partner_id` obligatorio; se quitaron los campos de efectivo.
- `account.bank.statement.line`: `ferommis_line_kind`, exclusión de la autoconciliación (V11) y
  bloqueo al borrar una línea de un lote (`UserError`).
- `product.template`: `ferommis_codigo`, `ferommis_behavior`, `ferommis_published` y sus
  restricciones; vista "Catálogo DataPixel" (Configuración) y campos en la ficha del producto.
- Rutas: `POST /lotes` (201; 200 si ya existía idéntico; `BIZ_011` con la lista de diferencias),
  `GET /lotes/{lote}`, `GET /catalogos` nuevo (con `?desde=`). `POST /comprobaciones`, `/cierre`,
  `/corte` y `/reversion` existen y responden `SRV_002`. El decorador acepta que el handler devuelva
  el código HTTP.
- Retirados: `ferommis.expense.type.map`, `batch_importer.py`, las rutas v2.1 de
  `/comprobaciones` y `validate_batch_envelope`. `depends` + `l10n_mx_edi`, `account_accountant`,
  `hr_expense`.

Ajuste a la v3.5 (5.1.2):

- `schemas.reference()` lee y valida el par `<x>_id` + `<x>_codigo` (los dos o ninguno; ID entero).
- `services/references.py`: `ReferenceResolver` busca por ID dentro de un dominio, confirma la clave
  y junta los problemas (`codigo_odoo` cuando la clave no corresponde). Lo usa el lote para el
  diario; la fase 4 lo usa para analítica, productos y cuentas.
- `POST /lotes` exige `journal_id` + `journal_code`; `BIZ_011` compara también `journal_id`; la
  respuesta trae `journal_id`.
- `GET /catalogos`: `id` en productos (variante), cuentas, analíticas, diarios y analítica del
  colaborador; lista `cuentas` nueva; `cuenta_no_deducibles` como objeto.

Pendiente de datos en la copia: ningún producto tiene `ferommis_codigo`, así que el catálogo sale
vacío hasta que contabilidad asigne las claves (pregunta 26). No hay colaboradores mapeados.

### 17.1 Qué se conserva

| Pieza | Estado |
|---|---|
| `controllers/auth.py`, `services/errors.py`, modelos de cliente y bitácora, `test_auth` | Sin cambios |
| `tax_resolver.py` | ✅ Se reusa tal cual |
| `attachment_store.py` | ✅ Reescrito en la fase 4 (preparar/adjuntar/CFDI recibido); en la fase 5 adjunta al asiento del lote o del depósito |
| Mapeo de impuestos | Sin cambios |

### 17.2 Qué cambia

| Pieza | Cambio |
|---|---|
| `batch_importer.py` | ✅ Borrado; `lot_service.py` abre y consulta (fase 3); `voucher_service.py` aplica comprobaciones con CFDI (fase 4). Falta el cierre (fase 6). Se sustituye por `lot_service.py` (abrir, consultar, cerrar) y `voucher_service.py` (aplicar una comprobación con bloqueo del lote) |
| `bank_builder.py` | ✅ Ya no recibe movimientos del EDC: crea la única línea del lote; lote repetido → idéntico 200 / distinto `BIZ_011` |
| `reconciler.py` | ✅ Factura → `set_line_bank_statement_line` (V3/V12); no deducible y depósito antes del corte → `add_line` / `create_deposit` con `edit_reconcile_line` (V9, fase 5) |
| `schemas.py` | ✅ `validate_lot()` y `validate_voucher()` |
| `controllers/main.py` | ✅ Rutas de la sección 6; desaparecen `POST /comprobaciones` y `GET /comprobaciones/{id}` |
| `ferommis.gastos.batch` | ✅ Campos de la sección 10; estados nuevos; `statement_line_id` único |
| `ferommis.collaborator.map` | ✅ `partner_id` |
| `account.bank.statement.line` | ✅ Exclusión del cron (V11); `ferommis_movement_type` quitado; bloqueo al borrar |
| `account.move.line` | ✅ `ferommis_external_ref` y `ferommis_voucher_id` (no únicos); `_get_aml_values` los conserva |
| Nuevo: `services/cut_service.py` | Corte de mes (solo por API) y liquidación contra 107.01.001 (5.8) |
| `ferommis.expense.type.map` | ✅ Se retira (modelo, vistas, accesos, menú) |
| Nuevo: `models/product_template.py` | ✅ `ferommis_codigo`, `ferommis_behavior` y sus restricciones (la publicación es `can_be_expensed`); vista del catálogo |
| `bill_builder.py` | ✅ Reescrito (fase 4): producto y cuenta por par ID + clave; ISH como línea con producto; propina sin cuenta a no deducibles; sin línea sintetizada ni `es_no_deducible`; V5 |
| `/catalogos` | ✅ Productos con `can_be_expensed` en lugar de tipos de gasto; parámetro `desde` |
| `res_config_settings.py` | Cuenta de funcionarios y empleados, diario de liquidación y cuenta de no deducibles |
| `__manifest__.py` | ✅ `depends` + `account_accountant`, `l10n_mx_edi`, `hr_expense` |
| `tests/test_bank_builder.py` | ✅ Sustituido por `test_lot_service.py` y `test_api_lotes.py` |
