-- Esquema y datos demo de la API legacy de FibraSur.
-- Se ejecuta al crear el contenedor de Postgres (docker-entrypoint-initdb.d)
-- y en los tests (reinicia el estado). Los secretos son SOLO de demostración.

DROP TABLE IF EXISTS tickets;
DROP TABLE IF EXISTS clientes;
DROP TABLE IF EXISTS oauth_clients;

-- Nombres "de legacy": cod_cliente, razon_social, cod_estado ('A'/'C').
CREATE TABLE clientes (
    cod_cliente  SERIAL PRIMARY KEY,
    razon_social TEXT NOT NULL,
    plan         TEXT NOT NULL,            -- Hogar | Pyme | Empresas
    sla          TEXT                      -- Oro | Plata | NULL
);

CREATE TABLE tickets (
    id          SERIAL PRIMARY KEY,
    cod_cliente INT  NOT NULL REFERENCES clientes(cod_cliente),
    asunto      TEXT NOT NULL,
    descripcion TEXT NOT NULL DEFAULT '',
    prioridad   TEXT NOT NULL DEFAULT 'media',   -- baja | media | alta | critica
    cod_estado  CHAR(1) NOT NULL DEFAULT 'A',    -- A = abierto, C = cerrado
    resolucion  TEXT,
    fecha_alta  TIMESTAMPTZ NOT NULL DEFAULT now(),
    version     INT NOT NULL DEFAULT 1           -- control de concurrencia optimista
);

-- Un cliente OAuth2 por rol. secret_sha256 = hash del secret (nunca en claro).
CREATE TABLE oauth_clients (
    client_id     TEXT PRIMARY KEY,
    secret_sha256 TEXT NOT NULL,
    rol           TEXT NOT NULL,
    scopes        TEXT NOT NULL                  -- separados por espacio
);

INSERT INTO clientes (razon_social, plan, sla) VALUES
    ('Estudio Contable Paz',  'Hogar',    NULL),
    ('Clinica Santa Ana',     'Empresas', 'Oro'),
    ('Panaderia Los Andes',   'Pyme',     NULL),
    ('Logistica Condor SA',   'Empresas', 'Plata');

INSERT INTO tickets (cod_cliente, asunto, descripcion, prioridad, cod_estado, resolucion) VALUES
    (2, 'ERR_9921_X en router FS3000', 'Cliente reporta ERR_9921_X desde las 10h', 'critica', 'A', NULL),
    (1, 'Lentitud en WiFi',            'Velocidad baja por la noche',              'media',   'A', NULL),
    (3, 'Factura duplicada',           'Se cobro dos veces el mes de mayo',        'baja',    'C', 'Se emitio nota de credito');

INSERT INTO oauth_clients (client_id, secret_sha256, rol, scopes) VALUES
    ('fibrasur-soporte', encode(sha256('soporte-secret'::bytea), 'hex'), 'soporte', 'tickets:read tickets:write'),
    ('fibrasur-rrhh',    encode(sha256('rrhh-secret'::bytea),    'hex'), 'rrhh',    ''),
    ('fibrasur-admin',   encode(sha256('admin-secret'::bytea),   'hex'), 'admin',   'tickets:read tickets:write tickets:delete');
