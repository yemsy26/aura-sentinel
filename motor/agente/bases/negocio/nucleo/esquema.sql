-- Tablas del núcleo. Las tablas propias de este negocio van en propio/esquema.sql.
CREATE TABLE IF NOT EXISTS sucursales (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
    direccion TEXT NOT NULL DEFAULT '',
    activo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY,
    usuario TEXT NOT NULL UNIQUE COLLATE NOCASE,
    nombre TEXT NOT NULL,
    clave_hash TEXT NOT NULL,
    rol TEXT NOT NULL CHECK (rol IN ('admin', 'gerente', 'cajero', 'operario')),
    sucursal_id INTEGER REFERENCES sucursales (id),
    activo INTEGER NOT NULL DEFAULT 1,
    clave_de_fabrica INTEGER NOT NULL DEFAULT 0
);

-- tipo 'producto' se vende; 'insumo' se consume al producir
CREATE TABLE IF NOT EXISTS productos (
    id INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE COLLATE NOCASE,
    tipo TEXT NOT NULL DEFAULT 'producto' CHECK (tipo IN ('producto', 'insumo')),
    unidad TEXT NOT NULL DEFAULT 'unidad',
    precio REAL NOT NULL DEFAULT 0 CHECK (precio >= 0),
    costo REAL NOT NULL DEFAULT 0 CHECK (costo >= 0),
    minimo REAL NOT NULL DEFAULT 0 CHECK (minimo >= 0),
    activo INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS existencias (
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    cantidad REAL NOT NULL DEFAULT 0 CHECK (cantidad >= 0),
    PRIMARY KEY (sucursal_id, producto_id)
);

-- historial de cada cambio de existencias; cantidad con signo
CREATE TABLE IF NOT EXISTS movimientos (
    id INTEGER PRIMARY KEY,
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    tipo TEXT NOT NULL CHECK (tipo IN ('compra', 'venta', 'produccion', 'consumo', 'merma', 'ajuste', 'anulacion')),
    cantidad REAL NOT NULL,
    costo_unitario REAL NOT NULL DEFAULT 0,
    usuario_id INTEGER REFERENCES usuarios (id),
    nota TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS recetas (
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    insumo_id INTEGER NOT NULL REFERENCES productos (id),
    cantidad REAL NOT NULL CHECK (cantidad > 0),
    PRIMARY KEY (producto_id, insumo_id)
);

CREATE TABLE IF NOT EXISTS cajas (
    id INTEGER PRIMARY KEY,
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    abierta_en TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    abierta_por INTEGER NOT NULL REFERENCES usuarios (id),
    monto_inicial REAL NOT NULL DEFAULT 0 CHECK (monto_inicial >= 0),
    cerrada_en TEXT,
    cerrada_por INTEGER REFERENCES usuarios (id),
    esperado REAL,
    contado REAL,
    nota TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS caja_abierta ON cajas (sucursal_id) WHERE cerrada_en IS NULL;

-- monto con signo: entra positivo, sale negativo
CREATE TABLE IF NOT EXISTS caja_movimientos (
    id INTEGER PRIMARY KEY,
    caja_id INTEGER NOT NULL REFERENCES cajas (id),
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    tipo TEXT NOT NULL CHECK (tipo IN ('venta', 'anticipo', 'devolucion', 'gasto', 'ingreso')),
    monto REAL NOT NULL,
    medio TEXT NOT NULL DEFAULT 'efectivo',
    motivo TEXT NOT NULL DEFAULT '',
    usuario_id INTEGER NOT NULL REFERENCES usuarios (id)
);

CREATE TABLE IF NOT EXISTS pedidos (
    id INTEGER PRIMARY KEY,
    creado_en TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios (id),
    cliente TEXT NOT NULL,
    telefono TEXT NOT NULL DEFAULT '',
    a_domicilio INTEGER NOT NULL DEFAULT 0,
    direccion TEXT NOT NULL DEFAULT '',
    para TEXT NOT NULL,
    estado TEXT NOT NULL DEFAULT 'pendiente' CHECK (estado IN ('pendiente', 'listo', 'entregado', 'cancelado')),
    total REAL NOT NULL CHECK (total >= 0),
    anticipo REAL NOT NULL DEFAULT 0 CHECK (anticipo >= 0),
    anticipo_medio TEXT NOT NULL DEFAULT 'efectivo',
    devuelto INTEGER NOT NULL DEFAULT 0,
    nota TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS pedido_lineas (
    pedido_id INTEGER NOT NULL REFERENCES pedidos (id),
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    cantidad REAL NOT NULL CHECK (cantidad > 0),
    precio REAL NOT NULL CHECK (precio >= 0)
);

-- las ventas no se borran: se anulan
CREATE TABLE IF NOT EXISTS ventas (
    id INTEGER PRIMARY KEY,
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios (id),
    total REAL NOT NULL CHECK (total >= 0),
    medio TEXT NOT NULL DEFAULT 'efectivo',
    pedido_id INTEGER REFERENCES pedidos (id),
    anulada INTEGER NOT NULL DEFAULT 0,
    motivo_anulacion TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS venta_lineas (
    venta_id INTEGER NOT NULL REFERENCES ventas (id),
    producto_id INTEGER NOT NULL REFERENCES productos (id),
    cantidad REAL NOT NULL CHECK (cantidad > 0),
    precio REAL NOT NULL CHECK (precio >= 0),
    costo REAL NOT NULL DEFAULT 0
);

-- cuentas de clientes: lo que se cobra por un trabajo o servicio. La cuenta es la factura.
CREATE TABLE IF NOT EXISTS cuentas (
    id INTEGER PRIMARY KEY,
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    sucursal_id INTEGER NOT NULL REFERENCES sucursales (id),
    usuario_id INTEGER NOT NULL REFERENCES usuarios (id),
    cliente TEXT NOT NULL,
    telefono TEXT NOT NULL DEFAULT '',
    origen TEXT,        -- lo que se cobra, p. ej. 'orden' o 'cita' (tabla de propio/)
    origen_id INTEGER,
    anulada_en TEXT,
    devuelto INTEGER NOT NULL DEFAULT 0
);

-- una sola cuenta viva por trabajo: no se puede facturar dos veces
CREATE UNIQUE INDEX IF NOT EXISTS una_cuenta_por_origen ON cuentas (origen, origen_id)
    WHERE origen IS NOT NULL AND anulada_en IS NULL;

CREATE TABLE IF NOT EXISTS cargos (
    id INTEGER PRIMARY KEY,
    cuenta_id INTEGER NOT NULL REFERENCES cuentas (id),
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    concepto TEXT NOT NULL,
    cantidad REAL NOT NULL CHECK (cantidad > 0),
    precio REAL NOT NULL CHECK (precio >= 0),
    costo REAL NOT NULL DEFAULT 0,
    producto_id INTEGER REFERENCES productos (id)
);

-- monto negativo = vuelto o devolución
CREATE TABLE IF NOT EXISTS abonos (
    id INTEGER PRIMARY KEY,
    cuenta_id INTEGER NOT NULL REFERENCES cuentas (id),
    fecha TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    usuario_id INTEGER NOT NULL REFERENCES usuarios (id),
    monto REAL NOT NULL CHECK (monto <> 0),
    medio TEXT NOT NULL DEFAULT 'efectivo',
    nota TEXT NOT NULL DEFAULT ''
);
