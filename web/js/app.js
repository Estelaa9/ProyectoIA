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
    if (!resp.ok) {
      const err = new Error(datos.error || "Ocurrió un error.");
      err.status = resp.status;
      throw err;
    }
    return datos;
  },

  esc(texto) {
    const d = document.createElement("div");
    d.textContent = texto ?? "";
    return d.innerHTML;
  },

  // Soles peruanos: "S/ 59.90"
  dinero(valor) {
    const n = Number(valor) || 0;
    return "S/ " + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  },

  pct(valor, dec = 1) {
    return valor == null ? "—" : `${Number(valor).toFixed(dec)}%`;
  },

  // Íconos de línea fina (SVG en línea, heredan el color del texto).
  icono(nombre) {
    const trazos = {
      buscar: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
      usuario: '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/>',
      usuarios: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6"/><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8M18 14.3c2.1.7 3.5 2.8 3.5 5.7"/>',
      caja: '<path d="M3.5 7.5 12 3l8.5 4.5v9L12 21l-8.5-4.5v-9Z"/><path d="M3.5 7.5 12 12l8.5-4.5M12 12v9"/>',
      alerta: '<path d="M12 3.5 2.5 20h19L12 3.5Z"/><path d="M12 10v4.5M12 17.5h.01"/>',
      escudo: '<path d="M12 3 4.5 6v5.5c0 4.7 3.2 8.2 7.5 9.5 4.3-1.3 7.5-4.8 7.5-9.5V6L12 3Z"/><path d="m9 12 2 2 4-4"/>',
      historial: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
      grafico: '<path d="M4 20V4M4 20h16"/><path d="m7 15 4-4 3 3 5-6"/>',
      rostro: '<path d="M4 8V5.5A1.5 1.5 0 0 1 5.5 4H8M16 4h2.5A1.5 1.5 0 0 1 20 5.5V8M20 16v2.5a1.5 1.5 0 0 1-1.5 1.5H16M8 20H5.5A1.5 1.5 0 0 1 4 18.5V16"/><path d="M9 10v.5M15 10v.5M9.5 15a3.5 3.5 0 0 0 5 0"/>',
      cuadricula: '<rect x="4" y="4" width="6.5" height="6.5" rx="1"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1"/>',
      lista: '<path d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.5" cy="6" r=".6"/><circle cx="4.5" cy="12" r=".6"/><circle cx="4.5" cy="18" r=".6"/>',
      mas: '<path d="M12 5v14M5 12h14"/>',
      editar: '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4Z"/><path d="m13.5 6.5 4 4"/>',
      basura: '<path d="M4 7h16M10 11v6M14 11v6"/><path d="M6 7l1 13h10l1-13M9 7V4h6v3"/>',
      recargar: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
      salir: '<path d="M14 4h5v16h-5"/><path d="M10 8l-4 4 4 4M6 12h10"/>',
      moneda: '<circle cx="12" cy="12" r="8.5"/><path d="M14.5 9.2c-.5-.8-1.4-1.2-2.5-1.2-1.5 0-2.6.8-2.6 2s1.1 1.7 2.6 2 2.6.8 2.6 2-1.1 2-2.6 2c-1.1 0-2-.4-2.5-1.2M12 6.5V8M12 16v1.5"/>',
      check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
      cruz: '<path d="M6 6l12 12M18 6 6 18"/>',
      menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
      camion: '<path d="M3 6.5h11v9.5H3z"/><path d="M14 10h3.8l3.2 3.3V16h-7"/><circle cx="7" cy="17.5" r="1.8"/><circle cx="17.5" cy="17.5" r="1.8"/>',
      recibo: '<path d="M6 3.5h12v17l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3-2 1.3v-17Z"/><path d="M9 8h6M9 11.5h6M9 15h3.5"/>',
    };
    return `<svg class="icono" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${trazos[nombre] || ""}</svg>`;
  },

  // Categoría deducida del nombre del producto (solo visual; la base de datos no cambia).
  CATEGORIAS: [
    ["Tecnología", /auricular|aud[ií]fono|reloj|c[aá]mara|teclado|parlante|celular|tablet|mouse|rat[oó]n/i],
    ["Accesorios", /mochila|bolso|cartera|billetera|gorr[ao]|lentes|gafas|cintur[oó]n/i],
    ["Hogar", /taza|l[aá]mpara|vela|coj[ií]n|florero|plato|manta/i],
    ["Calzado", /zapatilla|zapato|bota|sandalia|mocas[ií]n/i],
  ],
  categoria(p) {
    const c = this.CATEGORIAS.find(([, re]) => re.test(p.nombre || ""));
    return c ? c[0] : "Otros";
  },

  // Estado del stock según el stock mínimo del producto.
  estadoStock(p) {
    const minimo = p.stock_minimo ?? 5;
    if (p.stock <= 0) return { clase: "agotado", texto: "Agotado" };
    if (p.stock <= minimo) return { clase: "bajo", texto: "Stock bajo" };
    return { clase: "normal", texto: "Normal" };
  },

  toast(texto, tipo = "") {
    let t = document.querySelector(".toast");
    if (!t) {
      t = document.createElement("div");
      t.className = "toast";
      t.setAttribute("role", "status");
      document.body.appendChild(t);
    }
    t.textContent = texto;
    t.className = `toast visible ${tipo}`;
    clearTimeout(t._timer);
    t._timer = setTimeout(() => t.classList.remove("visible"), 3000);
  },

  mensaje(el, texto, tipo = "error") {
    el.textContent = texto;
    el.className = `mensaje visible ${tipo}`;
  },

  imagenProducto(p) {
    return p.imagen || "data:image/svg+xml;utf8," + encodeURIComponent(
      '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="500"><rect width="400" height="500" fill="#F7F3EA"/>' +
      '<g fill="none" stroke="#669BBC" stroke-width="3" stroke-linejoin="round"><path d="M160 220h80l-6 90h-68z"/>' +
      '<path d="M180 220v-12a20 20 0 0 1 40 0v12"/></g></svg>');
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
    return this.sesion;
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
    if (this.video) this.video.srcObject = null;
  }
}

// Las voces se cargan de forma asíncrona en algunos navegadores.
if ("speechSynthesis" in window) speechSynthesis.getVoices();
window.addEventListener("pagehide", () => document.querySelectorAll("video").forEach((v) => v.srcObject?.getTracks().forEach((t) => t.stop())));
