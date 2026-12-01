// Utilidades comunes para todas las páginas.

const App = {
  sesion: null,

  async api(ruta, opciones = {}) {
    const resp = await fetch(`/api/${ruta}`, {
      method: opciones.method || "GET",
      headers: opciones.body ? { "Content-Type": "application/json" } : {},
      body: opciones.body ? JSON.stringify(opciones.body) : undefined,
      credentials: "same-origin",
    });
    const datos = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(datos.error || "Ocurrió un error.");
    return datos;
  },

  esc(texto) {
    const d = document.createElement("div");
    d.textContent = texto ?? "";
    return d.innerHTML;
  },

  dinero(valor) {
    return new Intl.NumberFormat("es-ES", { style: "currency", currency: "EUR" }).format(valor);
  },

  toast(texto, tipo = "") {
    let t = document.querySelector(".toast");
    if (!t) {
      t = document.createElement("div");
      t.className = "toast";
      document.body.appendChild(t);
    }
    t.textContent = texto;
    t.className = `toast visible ${tipo}`;
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.remove("visible"), 2800);
  },

  mensaje(el, texto, tipo = "error") {
    el.textContent = texto;
    el.className = `mensaje visible ${tipo}`;
  },

  imagenProducto(p) {
    return p.imagen || "data:image/svg+xml;utf8," + encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="300"><rect width="400" height="300" fill="#f1ebff"/>' +
      '<text x="200" y="175" font-size="90" text-anchor="middle">🛍️</text></svg>');
  },

  // Saludo de voz con la Web Speech API.
  saludar(usuario) {
    return new Promise((resolve) => {
      const texto = `${usuario.genero === "femenino" ? "Bienvenida" : "Bienvenido"}, ${usuario.nombre}`;
      if (!("speechSynthesis" in window)) return resolve(texto);
      const voz = new SpeechSynthesisUtterance(texto);
      voz.lang = "es-ES";
      const vozEs = speechSynthesis.getVoices().find((v) => v.lang.startsWith("es"));
      if (vozEs) voz.voice = vozEs;
      voz.rate = 1;
      voz.onend = voz.onerror = () => resolve(texto);
      speechSynthesis.cancel();
      speechSynthesis.speak(voz);
      setTimeout(() => resolve(texto), 5000); // por si el navegador no dispara onend
    });
  },

  async cargarSesion() {
    this.sesion = await this.api("sesion");
    document.title = document.title.replace("{tienda}", this.sesion.tienda);
    document.querySelectorAll("[data-tienda]").forEach((el) => (el.textContent = this.sesion.tienda));
    this.pintarCabecera();
    return this.sesion;
  },

  pintarCabecera() {
    const nav = document.querySelector(".nav");
    if (!nav) return;
    const u = this.sesion.usuario;
    const actual = location.pathname;
    const enlace = (href, texto) => `<a href="${href}" class="${actual === href ? "activo" : ""}">${texto}</a>`;
    let html = enlace("/", "Catálogo");
    if (u) {
      html += enlace("/carrito", `Carrito <span class="contador" id="contador">${this.sesion.carrito}</span>`);
      if (u.es_admin) html += enlace("/admin", "Administración");
      html += `<span class="saludo-nav">Hola, <b>${this.esc(u.nombre)}</b></span>`;
      html += `<button class="enlace" id="salir">Salir</button>`;
    } else {
      html += enlace("/login", "Iniciar sesión");
      html += `<a href="/registro" class="btn chico" style="color:#fff">Crear cuenta</a>`;
    }
    nav.innerHTML = html;
    const salir = document.getElementById("salir");
    if (salir) salir.onclick = async () => { await this.api("logout", { method: "POST" }); location.href = "/login"; };
  },

  actualizarContador(n) {
    const c = document.getElementById("contador");
    if (c) c.textContent = n;
  },

  requiere(condicion, destino) {
    if (!condicion) { location.replace(destino); return false; }
    return true;
  },
};

// Controlador de cámara reutilizable (registro y verificación).
class Camara {
  constructor(contenedor) {
    this.contenedor = contenedor;
    this.video = contenedor.querySelector("video");
    this.stream = null;
  }

  async iniciar() {
    if (!navigator.mediaDevices?.getUserMedia) {
      throw new Error("Tu navegador no permite acceder a la cámara.");
    }
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" }, audio: false,
      });
    } catch (e) {
      throw new Error(e.name === "NotAllowedError"
        ? "Permiso de cámara denegado. Actívalo en el navegador para continuar."
        : "No se encontró ninguna cámara disponible.");
    }
    this.video.srcObject = this.stream;
    await this.video.play();
    this.contenedor.querySelector(".aviso")?.remove();
  }

  capturar() {
    const c = document.createElement("canvas");
    c.width = this.video.videoWidth || 640;
    c.height = this.video.videoHeight || 480;
    c.getContext("2d").drawImage(this.video, 0, 0, c.width, c.height);
    return c.toDataURL("image/jpeg", 0.85);
  }

  detener() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
  }
}

// Las voces se cargan de forma asíncrona en algunos navegadores.
if ("speechSynthesis" in window) speechSynthesis.getVoices();
window.addEventListener("pagehide", () => document.querySelectorAll("video").forEach((v) => v.srcObject?.getTracks().forEach((t) => t.stop())));
