"""
Sistema de inventario con acceso facial — servidor sin dependencias externas
(solo biblioteca estándar de Python).

Ejecutar:   python main.py
Abrir:      http://localhost:8000

Usuario inicial:  "admin" / contraseña "admin123".
En el primer ingreso (cuando aún nadie tiene rostro registrado) el sistema pide
registrar el rostro de esa persona. Solo los usuarios con rostro registrado pueden
entrar. Las cuentas nuevas se crean desde «Regístrate» (pantalla de login) o desde
el módulo «Usuarios», y en ambos casos incluyen las 5 capturas del rostro.

El reconocimiento facial se ejecuta en el navegador con face-api (detección,
puntos faciales y embeddings de 128 dimensiones). El servidor guarda los
embeddings y es quien calcula la similitud y decide si se concede el acceso.
"""

import base64
import hashlib
import hmac
import json
import math
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import unicodedata
import webbrowser
from datetime import datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, unquote

# ----------------------------------------------------------------------------
# Configuración
# ----------------------------------------------------------------------------
NOMBRE_TIENDA = os.environ.get("NOMBRE_TIENDA", "Mi Tienda")  # <- cambia aquí el nombre
PUERTO = int(os.environ.get("PUERTO", "8000"))

BASE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")
UPLOADS = os.path.join(WEB, "uploads")   # carpeta antigua de subidas (solo para migrar)
IMAGENES_PRODUCTOS = os.path.join(WEB, "Imagenes", "productos")  # imágenes subidas desde el panel
IMAGENES = os.path.join(WEB, "Imagenes")  # imágenes del proyecto (sí se suben a git)
DATOS = os.path.join(BASE, "datos")
DB_PATH = os.path.join(DATOS, "tienda.db")
# Copia del catálogo (productos y proveedores) que SÍ se sube a git y viaja en el ZIP.
# No contiene usuarios, contraseñas, datos faciales ni ventas.
CATALOGO = os.path.join(BASE, "catalogo", "catalogo.json")

PAGINAS = {
    "/": "admin.html",
    "/admin": "admin.html",
    "/login": "login.html",
    "/registro": "registro.html",
    "/verificacion": "verificacion.html",
}

MAX_BODY = 8 * 1024 * 1024  # 8 MB

# Reconocimiento facial
UMBRAL_POR_DEFECTO = 80.0    # % de similitud mínima para aceptar
MAX_INTENTOS = 3             # intentos faciales antes de bloquear
BLOQUEO_MINUTOS = 5          # duración del bloqueo temporal
MUESTRAS_REGISTRO = 5        # fotos/embeddings al registrar un rostro
MIN_FOTOGRAMAS = 5           # fotogramas mínimos al verificar
DIM_EMBEDDING = 128
STOCK_MINIMO_POR_DEFECTO = 5

# ----------------------------------------------------------------------------
# Base de datos
# ----------------------------------------------------------------------------
_db_lock = threading.Lock()


def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200_000)
    return f"{salt}${h.hex()}"


def check_password(password, stored):
    salt, _ = stored.split("$", 1)
    return hmac.compare_digest(hash_password(password, salt), stored)


def svg_placeholder(emoji, c1, c2):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300">'
        f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{c1}"/><stop offset="1" stop-color="{c2}"/>'
        f'</linearGradient></defs><rect width="400" height="300" fill="url(#g)"/>'
        f'<text x="200" y="185" font-size="120" text-anchor="middle">{emoji}</text></svg>'
    )
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


# (nombre, precio, stock, archivo en web/Imagenes sin extensión, emoji, color1, color2)
# Si existe web/Imagenes/<archivo>.jpg/.jpeg/.png/.webp/.gif se usa esa imagen;
# si no, se dibuja un marcador con el emoji.
PRODUCTOS_INICIALES = [
    ("Auriculares inalámbricos", 59.90, 15, "Audifonos", "🎧", "#6366f1", "#a855f7"),
    ("Reloj inteligente", 129.00, 8, "RelojInteligente", "⌚", "#0ea5e9", "#22d3ee"),
    ("Mochila urbana", 39.50, 20, "mochila1", "🎒", "#f97316", "#facc15"),
    ("Cámara instantánea", 89.99, 5, "Camara1", "📷", "#ec4899", "#f43f5e"),
    ("Taza de cerámica", 12.00, 40, "tazaCeramica", "☕", "#84cc16", "#10b981"),
    ("Zapatillas deportivas", 74.90, 12, "zapatillas1", "👟", "#14b8a6", "#3b82f6"),
    ("Lámpara de escritorio", 29.90, 0, "Lampara1", "💡", "#eab308", "#f97316"),
    ("Teclado mecánico", 99.00, 7, "teclado1", "⌨️", "#64748b", "#334155"),
]


def imagen_de_carpeta(archivo):
    """Devuelve '/Imagenes/<archivo>.<ext>' si existe en web/Imagenes, o None."""
    for ext in ("jpg", "jpeg", "png", "webp", "gif"):
        for nombre in (f"{archivo}.{ext}", f"{archivo}.{ext.upper()}"):
            if os.path.isfile(os.path.join(IMAGENES, nombre)):
                return f"/Imagenes/{nombre}"
    return None


def _agregar_columnas(con, tabla, columnas):
    """Migración simple: añade las columnas que falten a una tabla existente."""
    existentes = {f["name"] for f in con.execute(f"PRAGMA table_info({tabla})")}
    for nombre, definicion in columnas:
        if nombre not in existentes:
            con.execute(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {definicion}")


def init_db():
    os.makedirs(DATOS, exist_ok=True)   # en una descarga nueva (ZIP o clon) esta carpeta no existe
    os.makedirs(IMAGENES_PRODUCTOS, exist_ok=True)
    with db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                usuario TEXT NOT NULL UNIQUE,
                password TEXT NOT NULL,
                genero TEXT NOT NULL CHECK (genero IN ('femenino','masculino')),
                rostro TEXT,
                es_admin INTEGER NOT NULL DEFAULT 0,
                creado TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS productos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                precio REAL NOT NULL,
                stock INTEGER NOT NULL,
                imagen TEXT
            );
            CREATE TABLE IF NOT EXISTS accesos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario TEXT NOT NULL,
                fecha TEXT NOT NULL,
                hora TEXT NOT NULL,
                resultado TEXT NOT NULL,
                detalle TEXT
            );
            CREATE TABLE IF NOT EXISTS config (
                clave TEXT PRIMARY KEY,
                valor TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS proveedores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                ruc TEXT,
                telefono TEXT,
                email TEXT,
                direccion TEXT,
                creado TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS ventas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fecha TEXT NOT NULL,             -- fecha y hora ISO
                cliente TEXT,
                usuario TEXT NOT NULL,           -- quién registró la venta
                total REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS venta_detalle (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                venta_id INTEGER NOT NULL REFERENCES ventas(id),
                producto_id INTEGER,             -- puede quedar huérfano si se elimina el producto
                nombre TEXT NOT NULL,            -- nombre del producto al momento de la venta
                precio REAL NOT NULL,
                cantidad INTEGER NOT NULL,
                subtotal REAL NOT NULL
            );
            """
        )
        # Columnas nuevas (bases de datos creadas con versiones anteriores).
        _agregar_columnas(con, "usuarios", [
            ("activo", "INTEGER NOT NULL DEFAULT 1"),
            ("embeddings", "TEXT"),          # JSON: lista de 5 vectores de 128 valores
        ])
        _agregar_columnas(con, "productos", [
            ("stock_minimo", f"INTEGER NOT NULL DEFAULT {STOCK_MINIMO_POR_DEFECTO}"),
            ("proveedor_id", "INTEGER REFERENCES proveedores(id)"),
        ])
        _agregar_columnas(con, "accesos", [
            ("similitud", "REAL"),           # % de similitud (solo intentos faciales)
            ("umbral", "REAL"),              # umbral usado en ese intento
            ("vida", "INTEGER"),             # prueba de vida superada (1/0)
            ("calidad", "REAL"),             # calidad media de imagen (%)
            ("tiempo_ms", "INTEGER"),        # tiempo de verificación
            ("intento", "INTEGER"),          # número de intento (1..3)
        ])
        con.execute("INSERT OR IGNORE INTO config (clave, valor) VALUES ('umbral', ?)",
                    (str(UMBRAL_POR_DEFECTO),))

        if not con.execute("SELECT 1 FROM usuarios WHERE usuario='admin'").fetchone():
            con.execute(
                "INSERT INTO usuarios (nombre, usuario, password, genero, es_admin, creado) "
                "VALUES (?,?,?,?,1,?)",
                ("Administrador", "admin", hash_password("admin123"), "masculino", ahora()),
            )
        if not con.execute("SELECT 1 FROM productos").fetchone() and not importar_catalogo(con):
            con.executemany(
                "INSERT INTO productos (nombre, precio, stock, imagen) VALUES (?,?,?,?)",
                [(n, p, s, imagen_de_carpeta(f) or svg_placeholder(e, a, b))
                 for n, p, s, f, e, a, b in PRODUCTOS_INICIALES],
            )
        # Bases de datos ya existentes: si un producto inicial sigue con el marcador
        # y ahora hay imagen en web/Imagenes, se le asigna (no toca imágenes elegidas a mano).
        for n, _p, _s, f, _e, _a, _b in PRODUCTOS_INICIALES:
            ruta = imagen_de_carpeta(f)
            if ruta:
                con.execute(
                    "UPDATE productos SET imagen=? WHERE nombre=? AND imagen LIKE 'data:image/svg%'",
                    (ruta, n),
                )
        # Imágenes subidas con versiones anteriores (web/uploads, carpeta que no se sube a git):
        # se mueven a web/Imagenes/productos para que viajen con el proyecto.
        for f in con.execute("SELECT id, imagen FROM productos WHERE imagen LIKE '/uploads/%'").fetchall():
            nombre = os.path.basename(f["imagen"])
            origen = os.path.join(UPLOADS, nombre)
            if os.path.isfile(origen):
                os.replace(origen, os.path.join(IMAGENES_PRODUCTOS, nombre))
            if os.path.isfile(os.path.join(IMAGENES_PRODUCTOS, nombre)):
                con.execute("UPDATE productos SET imagen=? WHERE id=?", (f"/Imagenes/productos/{nombre}", f["id"]))


def ahora():
    return datetime.now().isoformat(timespec="seconds")


# ----------------------------------------------------------------------------
# Catálogo portátil (catalogo/catalogo.json)
# ----------------------------------------------------------------------------
_catalogo_lock = threading.Lock()
CAMPOS_PROVEEDOR = ("nombre", "ruc", "telefono", "email", "direccion")
CAMPOS_PRODUCTO = ("nombre", "precio", "stock", "stock_minimo", "imagen")


def exportar_catalogo():
    """Escribe productos y proveedores en catalogo/catalogo.json.
    Lectura y escritura van juntas bajo el mismo bloqueo, para que una exportación
    antigua nunca sobrescriba a una más reciente."""
    with _catalogo_lock:
        with db() as con:
            proveedores = [dict(f) for f in con.execute(
                "SELECT id, nombre, ruc, telefono, email, direccion FROM proveedores ORDER BY id")]
            productos = [dict(f) for f in con.execute(
                "SELECT nombre, precio, stock, stock_minimo, imagen, proveedor_id FROM productos ORDER BY id")]
        datos = {
            "descripcion": "Catálogo del inventario. Se actualiza solo y se carga al iniciar con una base de datos nueva.",
            "actualizado": ahora(),
            "proveedores": proveedores,
            "productos": productos,
        }
        os.makedirs(os.path.dirname(CATALOGO), exist_ok=True)
        temporal = CATALOGO + ".tmp"
        with open(temporal, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(temporal, CATALOGO)


def importar_catalogo(con):
    """Carga catalogo/catalogo.json en una base de datos vacía. Devuelve True si cargó algo."""
    if not os.path.isfile(CATALOGO):
        return False
    # Primero se lee y valida todo; si algo está mal no se inserta nada.
    try:
        with open(CATALOGO, encoding="utf-8") as f:
            datos = json.load(f)
        proveedores = [(v.get("id"), tuple(v.get(k) for k in CAMPOS_PROVEEDOR)) for v in datos.get("proveedores", [])]
        productos = [(str(p["nombre"]), float(p["precio"]), int(p["stock"]),
                      int(p.get("stock_minimo", STOCK_MINIMO_POR_DEFECTO)), p.get("imagen"), p.get("proveedor_id"))
                     for p in datos.get("productos", [])]
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"    Aviso: no se pudo leer {CATALOGO} ({e}); se usan los productos de ejemplo.")
        return False
    if not productos:
        return False
    nuevos_ids = {}
    for viejo_id, campos in proveedores:
        cur = con.execute(
            "INSERT INTO proveedores (nombre, ruc, telefono, email, direccion, creado) VALUES (?,?,?,?,?,?)",
            (*campos, ahora()))
        nuevos_ids[viejo_id] = cur.lastrowid
    for nombre, precio, stock, minimo, imagen, prov in productos:
        con.execute(
            "INSERT INTO productos (nombre, precio, stock, stock_minimo, imagen, proveedor_id) VALUES (?,?,?,?,?,?)",
            (nombre, precio, stock, minimo, imagen, nuevos_ids.get(prov)))
    print(f"    Catálogo cargado desde {CATALOGO}: {len(productos)} productos, {len(proveedores)} proveedores.")
    return True


def obtener_umbral():
    with db() as con:
        f = con.execute("SELECT valor FROM config WHERE clave='umbral'").fetchone()
    return float(f["valor"]) if f else UMBRAL_POR_DEFECTO


def registrar_acceso(usuario, exito, detalle, **metricas):
    t = datetime.now()
    with _db_lock, db() as con:
        con.execute(
            "INSERT INTO accesos (usuario, fecha, hora, resultado, detalle, "
            "similitud, umbral, vida, calidad, tiempo_ms, intento) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (usuario, t.strftime("%Y-%m-%d"), t.strftime("%H:%M:%S"),
             "Exitoso" if exito else "Fallido", detalle,
             metricas.get("similitud"), metricas.get("umbral"),
             None if metricas.get("vida") is None else int(bool(metricas["vida"])),
             metricas.get("calidad"), metricas.get("tiempo_ms"), metricas.get("intento")),
        )


def hay_rostros_registrados():
    with db() as con:
        return bool(con.execute(
            "SELECT 1 FROM usuarios WHERE embeddings IS NOT NULL AND activo=1").fetchone())


# ----------------------------------------------------------------------------
# Reconocimiento facial: comparación de embeddings
# ----------------------------------------------------------------------------
def validar_embeddings(lista, minimo, maximo):
    """Comprueba que sea una lista de vectores de 128 números finitos."""
    if not isinstance(lista, list) or not (minimo <= len(lista) <= maximo):
        return None
    limpios = []
    for v in lista:
        if not isinstance(v, list) or len(v) != DIM_EMBEDDING:
            return None
        try:
            fv = [float(x) for x in v]
        except (TypeError, ValueError):
            return None
        if not all(math.isfinite(x) and abs(x) < 5 for x in fv):
            return None
        limpios.append([round(x, 6) for x in fv])
    return limpios


def similitud(a, b):
    """
    Similitud (%) entre dos embeddings de face-api a partir de su distancia euclídea d.
    similitud = 100 · (1 − d² / 1,25), recortada a 0–100.
    Equivalencias: d = 0,25 → 95 %, d = 0,40 → 87 %, d = 0,50 → 80 %, d = 0,61 → 70 %.
    (face-api considera «misma persona» por debajo de d ≈ 0,6; 80 % equivale a d = 0,5,
    un criterio algo más estricto.)
    """
    d2 = sum((x - y) ** 2 for x, y in zip(a, b))
    return max(0.0, min(100.0, 100.0 * (1.0 - d2 / 1.25)))


def comparar(fotogramas, guardados):
    """Para cada fotograma toma la mejor similitud contra las muestras guardadas
    y devuelve la media de esos valores."""
    mejores = [max(similitud(f, g) for g in guardados) for f in fotogramas]
    return sum(mejores) / len(mejores), mejores


# ----------------------------------------------------------------------------
# Sesiones y bloqueos (en memoria)
# ----------------------------------------------------------------------------
SESIONES = {}   # token -> {"pendiente": usuario|None, "usuario": dict|None, "intentos": int, "registro_inicial": bool}
BLOQUEOS = {}   # usuario -> timestamp hasta el que está bloqueado
_bloqueo_lock = threading.Lock()


def segundos_bloqueo(usuario):
    with _bloqueo_lock:
        hasta = BLOQUEOS.get(usuario, 0)
        restante = hasta - time.time()
        if restante <= 0:
            BLOQUEOS.pop(usuario, None)
            return 0
        return int(restante) + 1


def bloquear(usuario):
    with _bloqueo_lock:
        BLOQUEOS[usuario] = time.time() + BLOQUEO_MINUTOS * 60


def cerrar_sesiones_de(usuario):
    for token, s in list(SESIONES.items()):
        u = s.get("usuario")
        if (u and u["usuario"] == usuario) or s.get("pendiente") == usuario:
            SESIONES.pop(token, None)


def slug(texto):
    """'Cámara Instantánea' -> 'camara-instantanea' (para nombres de archivo)."""
    t = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")[:40] or "producto"


def guardar_data_url(data_url, carpeta, nombre_base):
    m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", data_url or "", re.S)
    if not m:
        return None
    ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
    datos = base64.b64decode(m.group(2))
    nombre = f"{nombre_base}.{ext}"
    with open(os.path.join(carpeta, nombre), "wb") as f:
        f.write(datos)
    return nombre


# ----------------------------------------------------------------------------
# Servidor HTTP
# ----------------------------------------------------------------------------
class ApiError(Exception):
    def __init__(self, status, mensaje):
        super().__init__(mensaje)
        self.status = status
        self.mensaje = mensaje


class Handler(BaseHTTPRequestHandler):
    server_version = "Inventario/2.0"

    # --- utilidades -------------------------------------------------------
    def log_message(self, fmt, *args):
        if "/api/" in self.path:
            super().log_message(fmt, *args)

    def sesion(self, crear=False):
        c = cookies.SimpleCookie(self.headers.get("Cookie", ""))
        token = c["sid"].value if "sid" in c else None
        if token in SESIONES:
            return token, SESIONES[token]
        if not crear:
            return None, None
        token = secrets.token_urlsafe(32)
        SESIONES[token] = {"pendiente": None, "usuario": None, "intentos": 0, "registro_inicial": False}
        self._nueva_cookie = token
        return token, SESIONES[token]

    def usuario_actual(self):
        _, s = self.sesion()
        return s["usuario"] if s else None

    def requiere_login(self):
        u = self.usuario_actual()
        if not u:
            raise ApiError(401, "Debes iniciar sesión.")
        return u

    def _leer_cuerpo(self):
        """Lee el cuerpo completo al inicio de cada petición a la API. Así, aunque se
        responda con un error antes de usarlo, la conexión no se corta a medias."""
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "La solicitud es demasiado grande.")
        self._cuerpo = self.rfile.read(largo) if largo else b""

    def leer_json(self):
        if not self._cuerpo:
            return {}
        try:
            return json.loads(self._cuerpo)
        except json.JSONDecodeError:
            raise ApiError(400, "JSON inválido.")

    def enviar(self, status, cuerpo, tipo="application/json; charset=utf-8", extra=None):
        if isinstance(cuerpo, (dict, list)):
            cuerpo = json.dumps(cuerpo, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        token = getattr(self, "_nueva_cookie", None)
        if token:
            self.send_header("Set-Cookie", f"sid={token}; HttpOnly; SameSite=Lax; Path=/")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(cuerpo)

    def archivo(self, ruta):
        if not os.path.isfile(ruta):
            return self.enviar(404, {"error": "No encontrado"})
        tipo = mimetypes.guess_type(ruta)[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo.endswith("javascript"):
            tipo += "; charset=utf-8"
        with open(ruta, "rb") as f:
            self.enviar(200, f.read(), tipo)

    # --- despacho ---------------------------------------------------------
    def do_GET(self):
        self.despachar("GET")

    def do_POST(self):
        self.despachar("POST")

    def do_PUT(self):
        self.despachar("PUT")

    def do_DELETE(self):
        self.despachar("DELETE")

    def despachar(self, metodo):
        self._nueva_cookie = None
        self._cuerpo = b""
        ruta = unquote(urlparse(self.path).path)
        try:
            if ruta.startswith("/api/"):
                self._leer_cuerpo()
                return self.api(metodo, ruta[5:])
            if metodo != "GET":
                raise ApiError(405, "Método no permitido")
            if ruta in PAGINAS:
                return self.archivo(os.path.join(WEB, PAGINAS[ruta]))
            destino = os.path.normpath(os.path.join(WEB, ruta.lstrip("/")))
            if not destino.startswith(WEB + os.sep):
                raise ApiError(404, "No encontrado")
            return self.archivo(destino)
        except ApiError as e:
            self.enviar(e.status, {"error": e.mensaje})
        except Exception as e:  # noqa: BLE001
            self.log_error("Error interno: %r", e)
            self.enviar(500, {"error": "Error interno del servidor."})

    def api(self, metodo, ruta):
        rutas = [
            ("GET", r"sesion$", self.api_sesion),
            ("POST", r"login$", self.api_login),
            ("POST", r"registro$", self.api_registro),
            ("POST", r"registro-inicial$", self.api_registro_inicial),
            ("POST", r"verificar-rostro$", self.api_verificar_rostro),
            ("POST", r"logout$", self.api_logout),
            ("GET", r"productos$", self.api_productos),
            ("POST", r"admin/productos$", self.api_admin_crear),
            ("PUT", r"admin/productos/(\d+)$", self.api_admin_editar),
            ("DELETE", r"admin/productos/(\d+)$", self.api_admin_borrar),
            ("GET", r"admin/proveedores$", self.api_proveedores),
            ("POST", r"admin/proveedores$", self.api_proveedor_crear),
            ("PUT", r"admin/proveedores/(\d+)$", self.api_proveedor_editar),
            ("DELETE", r"admin/proveedores/(\d+)$", self.api_proveedor_borrar),
            ("GET", r"admin/ventas$", self.api_ventas),
            ("GET", r"admin/ventas/(\d+)$", self.api_venta_detalle),
            ("POST", r"admin/ventas$", self.api_venta_crear),
            ("GET", r"admin/accesos$", self.api_admin_accesos),
            ("GET", r"admin/usuarios$", self.api_admin_usuarios),
            ("POST", r"admin/usuarios$", self.api_admin_crear_usuario),
            ("PUT", r"admin/usuarios/(\d+)/estado$", self.api_admin_estado_usuario),
            ("PUT", r"admin/usuarios/(\d+)/rostro$", self.api_admin_rostro_usuario),
        ]
        for m, patron, fn in rutas:
            r = re.match(patron, ruta)
            if r and m == metodo:
                fn(*r.groups())
                if metodo != "GET" and ruta.startswith(("admin/productos", "admin/proveedores", "admin/ventas")):
                    try:
                        exportar_catalogo()   # mantiene catalogo/catalogo.json al día
                    except OSError as e:
                        self.log_error("No se pudo actualizar el catálogo: %r", e)
                return
        raise ApiError(404, "Ruta no encontrada")

    # --- autenticación ----------------------------------------------------
    def api_sesion(self):
        _, s = self.sesion()
        self.enviar(200, {
            "tienda": NOMBRE_TIENDA,
            "usuario": s["usuario"] if s else None,
            "pendiente": s["pendiente"] if s else None,
            "registro_inicial": bool(s and s.get("registro_inicial")),
            "intento": (s["intentos"] + 1) if s else 1,
            "max_intentos": MAX_INTENTOS,
            "umbral": obtener_umbral(),
            "min_fotogramas": MIN_FOTOGRAMAS,
            "muestras_registro": MUESTRAS_REGISTRO,
        })

    def api_login(self):
        d = self.leer_json()
        usuario = (d.get("usuario") or "").strip().lower()
        password = d.get("password") or ""
        espera = segundos_bloqueo(usuario)
        if espera:
            registrar_acceso(usuario, False, "Intento durante bloqueo temporal")
            raise ApiError(423, f"Demasiados intentos fallidos. Inténtalo de nuevo en {math.ceil(espera / 60)} min.")
        with db() as con:
            fila = con.execute("SELECT * FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
        if not fila:
            registrar_acceso(usuario or "(vacío)", False, "Usuario no existe")
            raise ApiError(401, "Usuario o contraseña incorrectos.")
        if not check_password(password, fila["password"]):
            registrar_acceso(usuario, False, "Contraseña incorrecta")
            raise ApiError(401, "Usuario o contraseña incorrectos.")
        if not fila["activo"]:
            registrar_acceso(usuario, False, "Usuario desactivado")
            raise ApiError(403, "Tu usuario está desactivado. Contacta al administrador.")

        registro_inicial = False
        if not fila["embeddings"]:
            if hay_rostros_registrados():
                registrar_acceso(usuario, False, "Rostro no registrado")
                raise ApiError(403, "Tu rostro aún no está registrado. Contacta al administrador.")
            registro_inicial = True  # primer ingreso del sistema: registra su propio rostro

        _, s = self.sesion(crear=True)
        s.update(pendiente=usuario, usuario=None, intentos=0, registro_inicial=registro_inicial)
        self.enviar(200, {"ok": True, "paso": "registro-inicial" if registro_inicial else "verificacion"})

    def api_registro_inicial(self):
        """Primer ingreso: quien entra con contraseña válida registra su rostro,
        solo mientras ningún usuario activo tenga rostro registrado."""
        _, s = self.sesion()
        if not s or not s["pendiente"] or not s.get("registro_inicial"):
            raise ApiError(400, "No hay un registro inicial pendiente.")
        if hay_rostros_registrados():
            s["registro_inicial"] = False
            raise ApiError(409, "Ya hay rostros registrados. Inicia sesión de nuevo.")
        d = self.leer_json()
        emb = validar_embeddings(d.get("embeddings"), MUESTRAS_REGISTRO, MUESTRAS_REGISTRO)
        if not emb:
            raise ApiError(400, f"Se necesitan {MUESTRAS_REGISTRO} capturas válidas del rostro.")
        self._guardar_rostro(s["pendiente"], emb)
        s["registro_inicial"] = False
        registrar_acceso(s["pendiente"], True, "Registro facial inicial")
        self.enviar(200, {"ok": True})

    def api_verificar_rostro(self):
        inicio = time.perf_counter()
        _, s = self.sesion()
        if not s or not s["pendiente"]:
            raise ApiError(400, "Primero ingresa tu usuario y contraseña.")
        if s.get("registro_inicial"):
            raise ApiError(400, "Primero registra tu rostro.")
        usuario = s["pendiente"]
        d = self.leer_json()
        fotogramas = validar_embeddings(d.get("fotogramas"), MIN_FOTOGRAMAS, 30)
        if not fotogramas:
            raise ApiError(400, f"Se necesitan al menos {MIN_FOTOGRAMAS} fotogramas con un rostro válido.")
        try:
            calidad = max(0.0, min(100.0, float(d.get("calidad") or 0)))
            tiempo_cliente = max(0, min(120_000, int(d.get("tiempo_ms") or 0)))
        except (TypeError, ValueError):
            raise ApiError(400, "Datos de verificación inválidos.")

        with db() as con:
            f = con.execute("SELECT id, nombre, usuario, genero, es_admin, activo, embeddings "
                            "FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
        if not f or not f["activo"] or not f["embeddings"]:
            s["pendiente"] = None
            raise ApiError(403, "Tu rostro aún no está registrado. Contacta al administrador.")

        umbral = obtener_umbral()
        sim, por_fotograma = comparar(fotogramas, json.loads(f["embeddings"]))
        sim = round(sim, 1)
        intento = s["intentos"] + 1
        aprobado = sim >= umbral
        tiempo_ms = tiempo_cliente + int((time.perf_counter() - inicio) * 1000)

        detalle = "Contraseña + verificación facial" if aprobado else "Similitud por debajo del umbral"
        registrar_acceso(usuario, aprobado, detalle, similitud=sim, umbral=umbral,
                         calidad=round(calidad, 1), tiempo_ms=tiempo_ms, intento=intento)

        resultado = {
            "aprobado": aprobado, "similitud": sim, "umbral": umbral,
            "calidad": round(calidad, 1), "tiempo_ms": tiempo_ms, "intento": intento,
            "max_intentos": MAX_INTENTOS, "fotogramas": len(fotogramas),
            "por_fotograma": [round(x, 1) for x in por_fotograma], "detalle": detalle,
            "bloqueado": False,
        }
        if aprobado:
            s.update(pendiente=None, intentos=0)
            s["usuario"] = {"id": f["id"], "nombre": f["nombre"], "usuario": f["usuario"],
                            "genero": f["genero"]}
            resultado["usuario"] = s["usuario"]
        else:
            s["intentos"] = intento
            if intento >= MAX_INTENTOS:
                bloquear(usuario)
                s.update(pendiente=None, intentos=0)
                resultado["bloqueado"] = True
                resultado["bloqueo_minutos"] = BLOQUEO_MINUTOS
        self.enviar(200, resultado)

    def api_logout(self):
        token, _ = self.sesion()
        SESIONES.pop(token, None)
        self.enviar(200, {"ok": True},
                    extra={"Set-Cookie": "sid=; Max-Age=0; Path=/"})

    # --- productos --------------------------------------------------------
    def api_productos(self):
        self.requiere_login()
        with db() as con:
            filas = con.execute(
                "SELECT p.*, v.nombre AS proveedor FROM productos p "
                "LEFT JOIN proveedores v ON v.id = p.proveedor_id ORDER BY p.id").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    def _validar_producto(self, d):
        nombre = (d.get("nombre") or "").strip()
        try:
            precio = round(float(d.get("precio")), 2)
            stock = int(d.get("stock"))
            minimo = int(d.get("stock_minimo", STOCK_MINIMO_POR_DEFECTO))
        except (TypeError, ValueError):
            raise ApiError(400, "Precio, stock y stock mínimo deben ser números.")
        if not nombre or precio < 0 or stock < 0 or minimo < 0:
            raise ApiError(400, "Revisa nombre, precio, stock y stock mínimo.")
        imagen = d.get("imagen") or ""
        if imagen.startswith("data:image/") and not imagen.startswith("data:image/svg"):
            # Se guarda en web/Imagenes/productos (carpeta incluida en git y en el ZIP del proyecto).
            archivo = guardar_data_url(imagen, IMAGENES_PRODUCTOS, f"{slug(nombre)}-{secrets.token_hex(3)}")
            if not archivo:
                raise ApiError(400, "Imagen no válida.")
            imagen = f"/Imagenes/productos/{archivo}"
        elif imagen.startswith("/Imagenes/"):
            destino = os.path.normpath(os.path.join(WEB, imagen.lstrip("/")))
            if not destino.startswith(IMAGENES + os.sep) or not os.path.isfile(destino):
                raise ApiError(400, "No existe esa imagen en la carpeta web/Imagenes.")
        elif imagen and not re.match(r"^(https?://|/uploads/|data:image/svg)", imagen):
            raise ApiError(400, "La imagen debe ser /Imagenes/archivo.jpg o una URL http:// o https://")
        proveedor = d.get("proveedor_id") or None
        if proveedor is not None:
            try:
                proveedor = int(proveedor)
            except (TypeError, ValueError):
                raise ApiError(400, "Proveedor inválido.")
            with db() as con:
                if not con.execute("SELECT 1 FROM proveedores WHERE id=?", (proveedor,)).fetchone():
                    raise ApiError(400, "El proveedor seleccionado no existe.")
        return nombre, precio, stock, minimo, imagen, proveedor

    def api_admin_crear(self):
        self.requiere_login()
        datos = self._validar_producto(self.leer_json())
        with _db_lock, db() as con:
            cur = con.execute(
                "INSERT INTO productos (nombre, precio, stock, stock_minimo, imagen, proveedor_id) "
                "VALUES (?,?,?,?,?,?)", datos)
        self.enviar(201, {"ok": True, "id": cur.lastrowid})

    def api_admin_editar(self, pid):
        self.requiere_login()
        nombre, precio, stock, minimo, imagen, proveedor = self._validar_producto(self.leer_json())
        with _db_lock, db() as con:
            con.execute("UPDATE productos SET nombre=?, precio=?, stock=?, stock_minimo=?, proveedor_id=? "
                        "WHERE id=?", (nombre, precio, stock, minimo, proveedor, pid))
            if imagen:
                con.execute("UPDATE productos SET imagen=? WHERE id=?", (imagen, pid))
        self.enviar(200, {"ok": True})

    def api_admin_borrar(self, pid):
        self.requiere_login()
        with _db_lock, db() as con:
            con.execute("DELETE FROM productos WHERE id=?", (pid,))
        self.enviar(200, {"ok": True})

    # --- proveedores -------------------------------------------------------
    def _validar_proveedor(self, d):
        def texto(clave, maximo):
            v = (d.get(clave) or "").strip()
            if len(v) > maximo:
                raise ApiError(400, f"El campo «{clave}» es demasiado largo.")
            return v or None
        nombre = texto("nombre", 80)
        if not nombre:
            raise ApiError(400, "El nombre del proveedor es obligatorio.")
        ruc = texto("ruc", 11)
        if ruc and not re.fullmatch(r"\d{11}", ruc):
            raise ApiError(400, "El RUC debe tener 11 dígitos.")
        telefono = texto("telefono", 20)
        if telefono and not re.fullmatch(r"[0-9 +()-]{6,20}", telefono):
            raise ApiError(400, "Teléfono inválido.")
        email = texto("email", 80)
        if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise ApiError(400, "Correo electrónico inválido.")
        return nombre, ruc, telefono, email, texto("direccion", 120)

    def api_proveedores(self):
        self.requiere_login()
        with db() as con:
            filas = con.execute(
                "SELECT v.*, (SELECT COUNT(*) FROM productos p WHERE p.proveedor_id = v.id) AS productos "
                "FROM proveedores v ORDER BY v.nombre COLLATE NOCASE").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    def api_proveedor_crear(self):
        self.requiere_login()
        datos = self._validar_proveedor(self.leer_json())
        with _db_lock, db() as con:
            cur = con.execute("INSERT INTO proveedores (nombre, ruc, telefono, email, direccion, creado) "
                              "VALUES (?,?,?,?,?,?)", (*datos, ahora()))
        self.enviar(201, {"ok": True, "id": cur.lastrowid})

    def api_proveedor_editar(self, vid):
        self.requiere_login()
        datos = self._validar_proveedor(self.leer_json())
        with _db_lock, db() as con:
            cur = con.execute("UPDATE proveedores SET nombre=?, ruc=?, telefono=?, email=?, direccion=? "
                              "WHERE id=?", (*datos, vid))
        if not cur.rowcount:
            raise ApiError(404, "Proveedor no encontrado.")
        self.enviar(200, {"ok": True})

    def api_proveedor_borrar(self, vid):
        self.requiere_login()
        with _db_lock, db() as con:
            n = con.execute("SELECT COUNT(*) FROM productos WHERE proveedor_id=?", (vid,)).fetchone()[0]
            if n:
                raise ApiError(409, f"No se puede eliminar: tiene {n} producto(s) asociado(s). "
                                    "Asígnales otro proveedor primero.")
            con.execute("DELETE FROM proveedores WHERE id=?", (vid,))
        self.enviar(200, {"ok": True})

    # --- ventas ------------------------------------------------------------
    def api_ventas(self):
        self.requiere_login()
        hoy = datetime.now().strftime("%Y-%m-%d")
        mes = hoy[:7]
        with db() as con:
            filas = con.execute(
                "SELECT v.*, (SELECT COALESCE(SUM(cantidad), 0) FROM venta_detalle d WHERE d.venta_id = v.id) "
                "AS articulos FROM ventas v ORDER BY v.fecha DESC, v.id DESC LIMIT 500").fetchall()
            r_hoy = con.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM ventas WHERE fecha LIKE ?",
                                (hoy + "%",)).fetchone()
            r_mes = con.execute("SELECT COUNT(*), COALESCE(SUM(total), 0) FROM ventas WHERE fecha LIKE ?",
                                (mes + "%",)).fetchone()
            unidades = con.execute(
                "SELECT COALESCE(SUM(d.cantidad), 0) FROM venta_detalle d JOIN ventas v ON v.id = d.venta_id "
                "WHERE v.fecha LIKE ?", (mes + "%",)).fetchone()[0]
            top = con.execute(
                "SELECT d.nombre, SUM(d.cantidad) AS unidades FROM venta_detalle d JOIN ventas v ON v.id = d.venta_id "
                "WHERE v.fecha LIKE ? GROUP BY d.nombre ORDER BY unidades DESC LIMIT 1", (mes + "%",)).fetchone()
        self.enviar(200, {
            "ventas": [dict(f) for f in filas],
            "resumen": {
                "hoy_ventas": r_hoy[0], "hoy_total": round(r_hoy[1], 2),
                "mes_ventas": r_mes[0], "mes_total": round(r_mes[1], 2), "mes_unidades": unidades,
                "mas_vendido": dict(top) if top else None,
            },
        })

    def api_venta_detalle(self, vid):
        self.requiere_login()
        with db() as con:
            v = con.execute("SELECT * FROM ventas WHERE id=?", (vid,)).fetchone()
            if not v:
                raise ApiError(404, "Venta no encontrada.")
            items = con.execute("SELECT * FROM venta_detalle WHERE venta_id=? ORDER BY id", (vid,)).fetchall()
        self.enviar(200, {**dict(v), "items": [dict(i) for i in items]})

    def api_venta_crear(self):
        u = self.requiere_login()
        d = self.leer_json()
        cliente = (d.get("cliente") or "").strip()[:80] or None
        cantidades = {}
        for item in d.get("items") or []:
            try:
                pid, cant = int(item.get("producto_id")), int(item.get("cantidad"))
            except (TypeError, ValueError, AttributeError):
                raise ApiError(400, "Datos de la venta inválidos.")
            if cant <= 0:
                raise ApiError(400, "Las cantidades deben ser mayores que cero.")
            cantidades[pid] = cantidades.get(pid, 0) + cant
        if not cantidades:
            raise ApiError(400, "Agrega al menos un producto a la venta.")

        with _db_lock, db() as con:   # todo o nada: si falta stock no se guarda nada
            lineas, total = [], 0.0
            for pid, cant in cantidades.items():
                p = con.execute("SELECT id, nombre, precio, stock FROM productos WHERE id=?", (pid,)).fetchone()
                if not p:
                    raise ApiError(400, "Uno de los productos ya no existe.")
                if cant > p["stock"]:
                    raise ApiError(400, f"Stock insuficiente de «{p['nombre']}»: quedan {p['stock']}.")
                sub = round(p["precio"] * cant, 2)
                total += sub
                lineas.append((p["id"], p["nombre"], p["precio"], cant, sub))
            cur = con.execute("INSERT INTO ventas (fecha, cliente, usuario, total) VALUES (?,?,?,?)",
                              (ahora(), cliente, u["usuario"], round(total, 2)))
            vid = cur.lastrowid
            for pid, nombre, precio, cant, sub in lineas:
                con.execute("INSERT INTO venta_detalle (venta_id, producto_id, nombre, precio, cantidad, subtotal) "
                            "VALUES (?,?,?,?,?,?)", (vid, pid, nombre, precio, cant, sub))
                con.execute("UPDATE productos SET stock = stock - ? WHERE id=?", (cant, pid))
        self.enviar(201, {"ok": True, "id": vid, "total": round(total, 2)})

    # --- historial de accesos --------------------------------------------
    def api_admin_accesos(self):
        self.requiere_login()
        with db() as con:
            filas = con.execute("SELECT * FROM accesos ORDER BY fecha DESC, hora DESC, id DESC LIMIT 500").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    # --- usuarios ---------------------------------------------------------
    def _guardar_rostro(self, usuario, embeddings):
        """Guarda solo los embeddings (vectores numéricos); no se guarda ninguna foto."""
        with _db_lock, db() as con:
            con.execute("UPDATE usuarios SET embeddings=? WHERE usuario=?",
                        (json.dumps(embeddings), usuario))

    def api_admin_usuarios(self):
        self.requiere_login()
        with db() as con:
            filas = con.execute(
                "SELECT id, nombre, usuario, genero, activo, creado, "
                "embeddings IS NOT NULL AS tiene_rostro FROM usuarios ORDER BY id").fetchall()
        yo = self.usuario_actual()["id"]
        self.enviar(200, [{**dict(f), "soy_yo": f["id"] == yo} for f in filas])

    def api_registro(self):
        """Registro público desde la pantalla de login (datos + 5 capturas del rostro)."""
        d = self.leer_json()
        self._crear_usuario(d)
        registrar_acceso((d.get("usuario") or "").strip().lower(), True, "Registro de cuenta")
        self.enviar(201, {"ok": True})

    def api_admin_crear_usuario(self):
        self.requiere_login()
        self._crear_usuario(self.leer_json())
        self.enviar(201, {"ok": True})

    def _crear_usuario(self, d):
        nombre = (d.get("nombre") or "").strip()
        usuario = (d.get("usuario") or "").strip().lower()
        password = d.get("password") or ""
        genero = d.get("genero")
        if not nombre or not usuario or not password:
            raise ApiError(400, "Completa todos los campos.")
        if not re.fullmatch(r"[a-z0-9_.]{3,30}", usuario):
            raise ApiError(400, "El usuario debe tener 3-30 caracteres (letras, números, _ o .).")
        if len(password) < 6:
            raise ApiError(400, "La contraseña debe tener al menos 6 caracteres.")
        if genero not in ("femenino", "masculino"):
            raise ApiError(400, "Selecciona un género.")
        emb = validar_embeddings(d.get("embeddings"), MUESTRAS_REGISTRO, MUESTRAS_REGISTRO)
        if not emb:
            raise ApiError(400, f"Registra el rostro con {MUESTRAS_REGISTRO} capturas válidas.")
        with _db_lock, db() as con:
            if con.execute("SELECT 1 FROM usuarios WHERE usuario=?", (usuario,)).fetchone():
                raise ApiError(409, "Ese nombre de usuario ya existe.")
            con.execute(
                "INSERT INTO usuarios (nombre, usuario, password, genero, creado) VALUES (?,?,?,?,?)",
                (nombre, usuario, hash_password(password), genero, ahora()),
            )
        self._guardar_rostro(usuario, emb)

    def api_admin_estado_usuario(self, uid):
        yo = self.requiere_login()
        activo = 1 if self.leer_json().get("activo") else 0
        if int(uid) == yo["id"] and not activo:
            raise ApiError(400, "No puedes desactivar tu propio usuario.")
        with _db_lock, db() as con:
            f = con.execute("SELECT usuario FROM usuarios WHERE id=?", (uid,)).fetchone()
            if not f:
                raise ApiError(404, "Usuario no encontrado.")
            con.execute("UPDATE usuarios SET activo=? WHERE id=?", (activo, uid))
        if not activo:
            cerrar_sesiones_de(f["usuario"])
        self.enviar(200, {"ok": True})

    def api_admin_rostro_usuario(self, uid):
        self.requiere_login()
        d = self.leer_json()
        emb = validar_embeddings(d.get("embeddings"), MUESTRAS_REGISTRO, MUESTRAS_REGISTRO)
        if not emb:
            raise ApiError(400, f"Registra el rostro con {MUESTRAS_REGISTRO} capturas válidas.")
        with db() as con:
            f = con.execute("SELECT usuario FROM usuarios WHERE id=?", (uid,)).fetchone()
        if not f:
            raise ApiError(404, "Usuario no encontrado.")
        self._guardar_rostro(f["usuario"], emb)
        self.enviar(200, {"ok": True})



def main():
    # La consola de Windows puede no admitir UTF-8 (emojis, tildes).
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")
    init_db()
    exportar_catalogo()
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), Handler)
    print(f"{NOMBRE_TIENDA} — inventario en http://localhost:{PUERTO}  (Ctrl+C para detener)")
    print("    Usuario inicial: admin / admin123")
    if not hay_rostros_registrados():
        print("    Primer ingreso: el sistema te pedirá registrar tu rostro.")
    print(f"    Base de datos: {DB_PATH}")
    if os.environ.get("ABRIR_NAVEGADOR", "1") == "1":
        threading.Timer(1.0, webbrowser.open, args=[f"http://localhost:{PUERTO}"]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")


if __name__ == "__main__":
    main()
