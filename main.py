"""
Tienda web básica — servidor sin dependencias externas (solo biblioteca estándar).

Ejecutar:   python main.py
Abrir:      http://localhost:8000

Administrador por defecto:  usuario "admin"  /  contraseña "admin123"
"""

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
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
UPLOADS = os.path.join(WEB, "uploads")
DATOS = os.path.join(BASE, "datos")
ROSTROS = os.path.join(DATOS, "rostros")
DB_PATH = os.path.join(DATOS, "tienda.db")

PAGINAS = {
    "/": "index.html",
    "/login": "login.html",
    "/registro": "registro.html",
    "/verificacion": "verificacion.html",
    "/carrito": "carrito.html",
    "/admin": "admin.html",
}

MAX_BODY = 8 * 1024 * 1024  # 8 MB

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


PRODUCTOS_INICIALES = [
    ("Auriculares inalámbricos", 59.90, 15, "🎧", "#6366f1", "#a855f7"),
    ("Reloj inteligente", 129.00, 8, "⌚", "#0ea5e9", "#22d3ee"),
    ("Mochila urbana", 39.50, 20, "🎒", "#f97316", "#facc15"),
    ("Cámara instantánea", 89.99, 5, "📷", "#ec4899", "#f43f5e"),
    ("Taza de cerámica", 12.00, 40, "☕", "#84cc16", "#10b981"),
    ("Zapatillas deportivas", 74.90, 12, "👟", "#14b8a6", "#3b82f6"),
    ("Lámpara de escritorio", 29.90, 0, "💡", "#eab308", "#f97316"),
    ("Teclado mecánico", 99.00, 7, "⌨️", "#64748b", "#334155"),
]


def init_db():
    os.makedirs(ROSTROS, exist_ok=True)
    os.makedirs(UPLOADS, exist_ok=True)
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
            """
        )
        if not con.execute("SELECT 1 FROM usuarios WHERE usuario='admin'").fetchone():
            con.execute(
                "INSERT INTO usuarios (nombre, usuario, password, genero, es_admin, creado) "
                "VALUES (?,?,?,?,1,?)",
                ("Administrador", "admin", hash_password("admin123"), "masculino", ahora()),
            )
        if not con.execute("SELECT 1 FROM productos").fetchone():
            con.executemany(
                "INSERT INTO productos (nombre, precio, stock, imagen) VALUES (?,?,?,?)",
                [(n, p, s, svg_placeholder(e, a, b)) for n, p, s, e, a, b in PRODUCTOS_INICIALES],
            )


def ahora():
    return datetime.now().isoformat(timespec="seconds")


def registrar_acceso(usuario, exito, detalle):
    t = datetime.now()
    with _db_lock, db() as con:
        con.execute(
            "INSERT INTO accesos (usuario, fecha, hora, resultado, detalle) VALUES (?,?,?,?,?)",
            (usuario, t.strftime("%Y-%m-%d"), t.strftime("%H:%M:%S"),
             "Exitoso" if exito else "Fallido", detalle),
        )


# ----------------------------------------------------------------------------
# Sesiones (en memoria)
# ----------------------------------------------------------------------------
SESIONES = {}  # token -> {"pendiente": usuario|None, "usuario": dict|None, "carrito": {id: cant}}


def guardar_data_url(data_url, carpeta, nombre_base):
    m = re.match(r"^data:image/(png|jpeg|jpg|webp|gif);base64,(.+)$", data_url or "", re.S)
    if not m:
        return None
    ext = "jpg" if m.group(1) == "jpeg" else m.group(1)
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
    server_version = "Tienda/1.0"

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
        SESIONES[token] = {"pendiente": None, "usuario": None, "carrito": {}}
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

    def requiere_admin(self):
        u = self.requiere_login()
        if not u["es_admin"]:
            raise ApiError(403, "Solo para administradores.")
        return u

    def leer_json(self):
        largo = int(self.headers.get("Content-Length") or 0)
        if largo > MAX_BODY:
            raise ApiError(413, "La solicitud es demasiado grande.")
        if not largo:
            return {}
        try:
            return json.loads(self.rfile.read(largo))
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
        ruta = unquote(urlparse(self.path).path)
        try:
            if ruta.startswith("/api/"):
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
            ("POST", r"registro$", self.api_registro),
            ("POST", r"login$", self.api_login),
            ("POST", r"verificar-rostro$", self.api_verificar_rostro),
            ("POST", r"logout$", self.api_logout),
            ("GET", r"productos$", self.api_productos),
            ("GET", r"carrito$", self.api_carrito),
            ("POST", r"carrito$", self.api_carrito_actualizar),
            ("POST", r"checkout$", self.api_checkout),
            ("POST", r"admin/productos$", self.api_admin_crear),
            ("PUT", r"admin/productos/(\d+)$", self.api_admin_editar),
            ("DELETE", r"admin/productos/(\d+)$", self.api_admin_borrar),
            ("GET", r"admin/accesos$", self.api_admin_accesos),
            ("GET", r"admin/usuarios$", self.api_admin_usuarios),
            ("GET", r"admin/rostro/(\d+)$", self.api_admin_rostro),
        ]
        for m, patron, fn in rutas:
            r = re.match(patron, ruta)
            if r and m == metodo:
                return fn(*r.groups())
        raise ApiError(404, "Ruta no encontrada")

    # --- autenticación ----------------------------------------------------
    def api_sesion(self):
        _, s = self.sesion()
        u = s["usuario"] if s else None
        carrito = sum(s["carrito"].values()) if s else 0
        self.enviar(200, {
            "tienda": NOMBRE_TIENDA,
            "usuario": u,
            "pendiente": s["pendiente"] if s else None,
            "carrito": carrito,
        })

    def api_registro(self):
        d = self.leer_json()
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
        with _db_lock, db() as con:
            if con.execute("SELECT 1 FROM usuarios WHERE usuario=?", (usuario,)).fetchone():
                raise ApiError(409, "Ese nombre de usuario ya existe.")
            rostro = guardar_data_url(d.get("rostro"), ROSTROS, usuario)
            if not rostro:
                raise ApiError(400, "Debes capturar tu rostro con la cámara.")
            con.execute(
                "INSERT INTO usuarios (nombre, usuario, password, genero, rostro, creado) "
                "VALUES (?,?,?,?,?,?)",
                (nombre, usuario, hash_password(password), genero, rostro, ahora()),
            )
        self.enviar(201, {"ok": True})

    def api_login(self):
        d = self.leer_json()
        usuario = (d.get("usuario") or "").strip().lower()
        password = d.get("password") or ""
        with db() as con:
            fila = con.execute("SELECT * FROM usuarios WHERE usuario=?", (usuario,)).fetchone()
        if not fila:
            registrar_acceso(usuario or "(vacío)", False, "Usuario no existe")
            raise ApiError(401, "Usuario o contraseña incorrectos.")
        if not check_password(password, fila["password"]):
            registrar_acceso(usuario, False, "Contraseña incorrecta")
            raise ApiError(401, "Usuario o contraseña incorrectos.")
        _, s = self.sesion(crear=True)
        s["pendiente"] = usuario
        s["usuario"] = None
        self.enviar(200, {"ok": True, "paso": "verificacion"})

    def api_verificar_rostro(self):
        _, s = self.sesion()
        if not s or not s["pendiente"]:
            raise ApiError(400, "Primero ingresa tu usuario y contraseña.")
        d = self.leer_json()
        usuario = s["pendiente"]
        imagen = d.get("imagen") or ""

        # --- VERIFICACIÓN FACIAL SIMULADA ---------------------------------
        # Por ahora solo se comprueba que llegó una captura válida de la cámara.
        # Aquí se integraría un comparador real (p. ej. face_recognition)
        # contra datos/rostros/<usuario>.jpg.
        valida = bool(re.match(r"^data:image/(png|jpeg|webp);base64,.{1000,}", imagen, re.S))
        if not valida:
            registrar_acceso(usuario, False, "Verificación facial fallida")
            raise ApiError(401, "No se pudo verificar tu rostro. Inténtalo de nuevo.")

        with db() as con:
            f = con.execute(
                "SELECT id, nombre, usuario, genero, es_admin FROM usuarios WHERE usuario=?",
                (usuario,),
            ).fetchone()
        s["pendiente"] = None
        s["usuario"] = {k: f[k] for k in f.keys()}
        s["usuario"]["es_admin"] = bool(f["es_admin"])
        registrar_acceso(usuario, True, "Contraseña + verificación facial")
        self.enviar(200, {"ok": True, "usuario": s["usuario"]})

    def api_logout(self):
        token, _ = self.sesion()
        SESIONES.pop(token, None)
        self.enviar(200, {"ok": True},
                    extra={"Set-Cookie": "sid=; Max-Age=0; Path=/"})

    # --- catálogo y carrito ----------------------------------------------
    def api_productos(self):
        with db() as con:
            filas = con.execute("SELECT * FROM productos ORDER BY id").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    def _carrito_detalle(self, s):
        items = []
        total = 0.0
        if s["carrito"]:
            with db() as con:
                for pid, cant in list(s["carrito"].items()):
                    p = con.execute("SELECT * FROM productos WHERE id=?", (pid,)).fetchone()
                    if not p:
                        del s["carrito"][pid]
                        continue
                    sub = round(p["precio"] * cant, 2)
                    total += sub
                    items.append({**dict(p), "cantidad": cant, "subtotal": sub})
        return {"items": items, "total": round(total, 2)}

    def api_carrito(self):
        self.requiere_login()
        _, s = self.sesion()
        self.enviar(200, self._carrito_detalle(s))

    def api_carrito_actualizar(self):
        self.requiere_login()
        _, s = self.sesion()
        d = self.leer_json()
        pid = int(d.get("producto_id", 0))
        modo = d.get("modo", "sumar")  # "sumar" o "fijar"
        cant = int(d.get("cantidad", 1))
        with db() as con:
            p = con.execute("SELECT * FROM productos WHERE id=?", (pid,)).fetchone()
        if not p:
            raise ApiError(404, "Producto no encontrado.")
        nueva = s["carrito"].get(pid, 0) + cant if modo == "sumar" else cant
        if nueva > p["stock"]:
            raise ApiError(400, f"Solo hay {p['stock']} unidades de «{p['nombre']}».")
        if nueva <= 0:
            s["carrito"].pop(pid, None)
        else:
            s["carrito"][pid] = nueva
        self.enviar(200, {**self._carrito_detalle(s), "cantidad_total": sum(s["carrito"].values())})

    def api_checkout(self):
        self.requiere_login()
        _, s = self.sesion()
        if not s["carrito"]:
            raise ApiError(400, "Tu carrito está vacío.")
        with _db_lock, db() as con:
            for pid, cant in s["carrito"].items():
                p = con.execute("SELECT nombre, stock FROM productos WHERE id=?", (pid,)).fetchone()
                if not p or p["stock"] < cant:
                    raise ApiError(400, f"Stock insuficiente para «{p['nombre'] if p else pid}».")
            detalle = self._carrito_detalle(s)
            for pid, cant in s["carrito"].items():
                con.execute("UPDATE productos SET stock = stock - ? WHERE id=?", (cant, pid))
        s["carrito"] = {}
        self.enviar(200, {"ok": True, "total": detalle["total"]})

    # --- administración ---------------------------------------------------
    def _validar_producto(self, d):
        nombre = (d.get("nombre") or "").strip()
        try:
            precio = round(float(d.get("precio")), 2)
            stock = int(d.get("stock"))
        except (TypeError, ValueError):
            raise ApiError(400, "Precio y stock deben ser números.")
        if not nombre or precio < 0 or stock < 0:
            raise ApiError(400, "Revisa nombre, precio y stock.")
        imagen = d.get("imagen") or ""
        if imagen.startswith("data:image/") and not imagen.startswith("data:image/svg"):
            archivo = guardar_data_url(imagen, UPLOADS, secrets.token_hex(8))
            if not archivo:
                raise ApiError(400, "Imagen no válida.")
            imagen = f"/uploads/{archivo}"
        elif imagen and not re.match(r"^(https?://|/uploads/|data:image/svg)", imagen):
            raise ApiError(400, "La URL de la imagen debe empezar por http:// o https://")
        return nombre, precio, stock, imagen

    def api_admin_crear(self):
        self.requiere_admin()
        datos = self._validar_producto(self.leer_json())
        with _db_lock, db() as con:
            cur = con.execute(
                "INSERT INTO productos (nombre, precio, stock, imagen) VALUES (?,?,?,?)", datos)
        self.enviar(201, {"ok": True, "id": cur.lastrowid})

    def api_admin_editar(self, pid):
        self.requiere_admin()
        nombre, precio, stock, imagen = self._validar_producto(self.leer_json())
        with _db_lock, db() as con:
            if imagen:
                con.execute("UPDATE productos SET nombre=?, precio=?, stock=?, imagen=? WHERE id=?",
                            (nombre, precio, stock, imagen, pid))
            else:
                con.execute("UPDATE productos SET nombre=?, precio=?, stock=? WHERE id=?",
                            (nombre, precio, stock, pid))
        self.enviar(200, {"ok": True})

    def api_admin_borrar(self, pid):
        self.requiere_admin()
        with _db_lock, db() as con:
            con.execute("DELETE FROM productos WHERE id=?", (pid,))
        for s in SESIONES.values():
            s["carrito"].pop(int(pid), None)
        self.enviar(200, {"ok": True})

    def api_admin_accesos(self):
        self.requiere_admin()
        with db() as con:
            filas = con.execute("SELECT * FROM accesos ORDER BY id DESC LIMIT 500").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    def api_admin_usuarios(self):
        self.requiere_admin()
        with db() as con:
            filas = con.execute(
                "SELECT id, nombre, usuario, genero, es_admin, creado, rostro IS NOT NULL AS tiene_rostro "
                "FROM usuarios ORDER BY id").fetchall()
        self.enviar(200, [dict(f) for f in filas])

    def api_admin_rostro(self, uid):
        self.requiere_admin()
        with db() as con:
            f = con.execute("SELECT rostro FROM usuarios WHERE id=?", (uid,)).fetchone()
        if not f or not f["rostro"]:
            raise ApiError(404, "Sin rostro registrado.")
        self.archivo(os.path.join(ROSTROS, f["rostro"]))


def main():
    # La consola de Windows puede no admitir UTF-8 (emojis, tildes).
    for flujo in (sys.stdout, sys.stderr):
        if hasattr(flujo, "reconfigure"):
            flujo.reconfigure(encoding="utf-8", errors="replace")
    init_db()
    servidor = ThreadingHTTPServer(("127.0.0.1", PUERTO), Handler)
    print(f"🛍️  {NOMBRE_TIENDA} en http://localhost:{PUERTO}  (Ctrl+C para detener)")
    print("    Admin por defecto: admin / admin123")
    print(f"    Base de datos: {DB_PATH}")
    if os.environ.get("ABRIR_NAVEGADOR", "1") == "1":
        threading.Timer(1.0, webbrowser.open, args=[f"http://localhost:{PUERTO}"]).start()
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nServidor detenido.")


if __name__ == "__main__":
    main()
