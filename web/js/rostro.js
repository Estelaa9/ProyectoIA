// Reconocimiento facial en el navegador con face-api (@vladmandic/face-api).
// - Detección de rostros (TinyFaceDetector), 68 puntos faciales y embeddings de 128 valores.
// - Control de calidad: 1 solo rostro, centrado, tamaño suficiente y buena iluminación.
// El servidor guarda los embeddings y es quien calcula la similitud y decide el acceso.

const Rostro = {
  MODELOS: "https://cdn.jsdelivr.net/npm/@vladmandic/face-api@1.7.15/model",
  _carga: null,

  cargar() {
    if (!this._carga) {
      this._carga = (async () => {
        if (!window.faceapi) {
          throw new Error("No se pudo cargar el reconocimiento facial. Revisa tu conexión a internet y recarga la página.");
        }
        await Promise.all([
          faceapi.nets.tinyFaceDetector.loadFromUri(this.MODELOS),
          faceapi.nets.faceLandmark68Net.loadFromUri(this.MODELOS),
          faceapi.nets.faceRecognitionNet.loadFromUri(this.MODELOS),
        ]);
      })().catch((e) => {
        this._carga = null;
        throw e.message?.includes("reconocimiento") ? e
          : new Error("No se pudieron descargar los modelos faciales. Revisa tu conexión a internet.");
      });
    }
    return this._carga;
  },

  _opciones(tamano = 416) {
    return new faceapi.TinyFaceDetectorOptions({ inputSize: tamano, scoreThreshold: 0.5 });
  },

  // Rostros con puntos faciales y embedding (más lento: para capturas).
  detectarCompleto(video) {
    return faceapi.detectAllFaces(video, this._opciones(416)).withFaceLandmarks().withFaceDescriptors();
  },

  // Brillo medio (0–255) de la zona del rostro.
  brillo(video, caja) {
    const c = document.createElement("canvas");
    c.width = c.height = 48;
    const ctx = c.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(video, caja.x, caja.y, caja.width, caja.height, 0, 0, 48, 48);
    const px = ctx.getImageData(0, 0, 48, 48).data;
    let suma = 0;
    for (let i = 0; i < px.length; i += 4) suma += 0.299 * px[i] + 0.587 * px[i + 1] + 0.114 * px[i + 2];
    return suma / (px.length / 4);
  },

  // Evalúa la calidad de una detección. Devuelve { ok, motivos[], puntaje 0–100 }.
  calidad(detecciones, video) {
    if (!detecciones.length) return { ok: false, motivos: ["No se detectó ningún rostro"], puntaje: 0 };
    if (detecciones.length > 1) {
      return { ok: false, motivos: [`Se detectaron ${detecciones.length} rostros; debe haber solo uno`], puntaje: 0 };
    }
    const d = detecciones[0];
    const caja = d.detection.box;
    const W = video.videoWidth, H = video.videoHeight;
    const tamano = caja.width / W;
    const dx = Math.abs(caja.x + caja.width / 2 - W / 2) / W;
    const dy = Math.abs(caja.y + caja.height / 2 - H / 2) / H;
    const luz = this.brillo(video, caja);
    const motivos = [];
    if (tamano < 0.2) motivos.push("Acércate un poco más a la cámara");
    if (dx > 0.15 || dy > 0.18) motivos.push("Centra tu rostro en el óvalo");
    if (luz < 60) motivos.push("Hay poca luz: busca un lugar más iluminado");
    if (luz > 215) motivos.push("Hay demasiada luz o un reflejo fuerte");
    if (d.detection.score < 0.6) motivos.push("El rostro no se ve con claridad");
    const lim = (x) => Math.max(0, Math.min(1, x));
    const puntaje = 100 * (
      0.3 * lim(d.detection.score) +
      0.25 * lim(tamano / 0.3) +
      0.25 * lim(1 - Math.max(dx / 0.3, dy / 0.36)) +
      0.2 * lim(1 - Math.abs(luz - 135) / 135)
    );
    return { ok: !motivos.length, motivos, puntaje: Math.round(puntaje), luz: Math.round(luz) };
  },

  // Giro horizontal aproximado: desplazamiento de la nariz respecto al centro de los ojos.
  giro(puntos) {
    const centro = (p) => ({ x: p.reduce((s, q) => s + q.x, 0) / p.length, y: p.reduce((s, q) => s + q.y, 0) / p.length });
    const iz = centro(puntos.getLeftEye()), de = centro(puntos.getRightEye());
    const nariz = puntos.getNose()[3];
    return (nariz.x - (iz.x + de.x) / 2) / Math.hypot(de.x - iz.x, de.y - iz.y);
  },

  vector(descriptor) {
    return Array.from(descriptor, (v) => +v.toFixed(6));
  },

  // Dibuja el «escaneo» sobre la cámara: esquinas alrededor del rostro y malla de puntos faciales.
  dibujarEscaneo(lienzo, video, det, color = "#669BBC") {
    const W = video.videoWidth, H = video.videoHeight;
    if (!W || !lienzo) return;
    if (lienzo.width !== W) { lienzo.width = W; lienzo.height = H; }
    const ctx = lienzo.getContext("2d");
    ctx.clearRect(0, 0, W, H);
    if (!det) return;
    const { x, y, width: w, height: h } = det.detection.box;
    const l = Math.min(w, h) * 0.22;
    ctx.lineCap = "round";
    // Esquinas del recuadro
    ctx.strokeStyle = "#FFFFFF";
    ctx.lineWidth = Math.max(3, W / 200);
    ctx.beginPath();
    for (const [cx, cy, dx, dy] of [[x, y, 1, 1], [x + w, y, -1, 1], [x, y + h, 1, -1], [x + w, y + h, -1, -1]]) {
      ctx.moveTo(cx, cy + dy * l); ctx.lineTo(cx, cy); ctx.lineTo(cx + dx * l, cy);
    }
    ctx.stroke();
    // Contornos del rostro (malla)
    const pts = det.landmarks;
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.75;
    ctx.lineWidth = Math.max(1.2, W / 480);
    const trazo = (p, cerrar) => {
      ctx.beginPath();
      p.forEach((q, i) => (i ? ctx.lineTo(q.x, q.y) : ctx.moveTo(q.x, q.y)));
      if (cerrar) ctx.closePath();
      ctx.stroke();
    };
    trazo(pts.getJawOutline());
    trazo(pts.getLeftEyeBrow()); trazo(pts.getRightEyeBrow());
    trazo(pts.getNose());
    trazo(pts.getLeftEye(), true); trazo(pts.getRightEye(), true);
    trazo(pts.getMouth(), true);
    // Puntos
    ctx.globalAlpha = 1;
    ctx.fillStyle = "#FFFFFF";
    const r = Math.max(1.6, W / 320);
    for (const q of pts.positions) { ctx.beginPath(); ctx.arc(q.x, q.y, r, 0, Math.PI * 2); ctx.fill(); }
  },

  limpiarEscaneo(lienzo) {
    lienzo?.getContext("2d").clearRect(0, 0, lienzo.width, lienzo.height);
  },

  espera: (ms) => new Promise((r) => setTimeout(r, ms)),

  // Captura varios fotogramas válidos. Devuelve { vectores, calidad media, motivos }.
  async capturarFotogramas(video, { cantidad = 5, limiteMs = 15000, alProgreso, alFotograma } = {}) {
    const fin = performance.now() + limiteMs;
    const vectores = [], puntajes = [], motivos = {};
    while (vectores.length < cantidad && performance.now() < fin) {
      const dets = await this.detectarCompleto(video);
      const q = this.calidad(dets, video);
      alFotograma?.(dets.length === 1 ? dets[0] : null, q);
      if (q.ok) {
        vectores.push(this.vector(dets[0].descriptor));
        puntajes.push(q.puntaje);
        alProgreso?.(vectores.length, cantidad);
      } else {
        q.motivos.forEach((m) => (motivos[m] = (motivos[m] || 0) + 1));
      }
      await this.espera(120);
    }
    const media = puntajes.length ? puntajes.reduce((a, b) => a + b, 0) / puntajes.length : 0;
    const principal = Object.entries(motivos).sort((a, b) => b[1] - a[1])[0]?.[0];
    return { vectores, calidad: Math.round(media), motivo: principal };
  },
};

// ---------------------------------------------------------------------------
// Componente de registro facial: 5 fotos guiadas con control de calidad.
// ---------------------------------------------------------------------------
class RegistroFacial {
  static PASOS = [
    "Mira al frente",
    "Gira un poco a la izquierda",
    "Gira un poco a la derecha",
    "Levanta un poco la barbilla",
    "Baja un poco la barbilla",
  ];

  constructor(contenedor) {
    this.el = contenedor;
    this.el.classList.add("registro-facial");
    this.el.innerHTML = `
      <div class="camara" data-r="marco">
        <video playsinline muted></video>
        <canvas class="escaneo" data-r="lienzo"></canvas>
        <div class="guia"></div>
        <span class="indicacion" data-r="indicacion">${RegistroFacial.PASOS[0]}</span>
        <span class="chip-escaneo" data-r="chip" hidden></span>
        <div class="aviso">Pulsa «Activar cámara» para registrar el rostro.</div>
      </div>
      <ol class="pasos-foto" data-r="pasos">
        ${RegistroFacial.PASOS.map((p, i) => `<li data-i="${i}"><span class="punto">${i + 1}</span><span class="texto">${p}</span></li>`).join("")}
      </ol>
      <p class="estado-foto" data-r="estado" aria-live="polite"></p>
      <div class="acciones-camara">
        <button type="button" class="btn secundario chico" data-r="activar">Activar cámara</button>
        <button type="button" class="btn chico" data-r="capturar" disabled>Capturar foto 1 de 5</button>
      </div>`;
    this.$ = (n) => this.el.querySelector(`[data-r="${n}"]`);
    this.camara = new Camara(this.$("marco"));
    this.$("activar").addEventListener("click", () => this.activar());
    this.$("capturar").addEventListener("click", () => this.capturar());
    this.reiniciar();
  }

  reiniciar() {
    this.muestras = [];
    this.giros = [];
    Rostro.limpiarEscaneo(this.$("lienzo"));
    if (this.$("chip")) this.$("chip").hidden = true;
    this.pintar();
    this.estado("");
  }

  completo() { return this.muestras.length === RegistroFacial.PASOS.length; }
  datos() { return { embeddings: this.muestras }; }

  estado(texto, tipo = "") {
    const e = this.$("estado");
    e.textContent = texto;
    e.className = `estado-foto ${tipo}`;
  }

  pintar() {
    const n = this.muestras.length;
    this.el.querySelectorAll(".pasos-foto li").forEach((li, i) => {
      li.classList.toggle("hecho", i < n);
      li.classList.toggle("actual", i === n);
    });
    const fin = this.completo();
    this.$("indicacion").textContent = fin ? "Registro completo" : RegistroFacial.PASOS[n];
    const b = this.$("capturar");
    b.textContent = fin ? "5 de 5 capturadas ✓" : `Capturar foto ${n + 1} de 5`;
    b.disabled = fin || !this.camara.stream;
    this.$("marco").classList.toggle("ok", fin);
    this.el.dispatchEvent(new CustomEvent("cambio", { detail: { completo: fin } }));
  }

  async activar() {
    const b = this.$("activar");
    b.disabled = true;
    try {
      this.estado("Cargando modelos faciales…");
      await Rostro.cargar();
      this.camara.detener();
      this.reiniciar();
      await this.camara.iniciar();
      this.estado("Sigue la indicación y pulsa «Capturar».");
      b.textContent = "Reiniciar registro";
    } catch (e) {
      this.estado(e.message, "error");
    } finally {
      b.disabled = false;
      this.pintar();
    }
  }

  async capturar() {
    const b = this.$("capturar");
    const paso = this.muestras.length;
    b.disabled = true;
    this.estado("Analizando la foto…");
    try {
      const video = this.camara.video;
      const dets = await Rostro.detectarCompleto(video);
      const q = Rostro.calidad(dets, video);
      this.escaneo(dets.length === 1 ? dets[0] : null, q);
      if (!q.ok) return this.estado(`Repite la foto: ${q.motivos.join(". ")}.`, "error");

      const g = Rostro.giro(dets[0].landmarks);
      if (paso === 0 && Math.abs(g) > 0.12) return this.estado("Repite la foto: mira directamente al frente.", "error");
      if (paso === 1 && Math.abs(g) < 0.05) return this.estado("Repite la foto: gira la cabeza un poco más.", "error");
      if (paso === 2) {
        if (Math.abs(g) < 0.05) return this.estado("Repite la foto: gira la cabeza un poco más.", "error");
        if (Math.sign(g) === Math.sign(this.giros[1])) return this.estado("Repite la foto: gira hacia el otro lado.", "error");
      }

      this.muestras.push(Rostro.vector(dets[0].descriptor));
      this.giros.push(g);
      this.estado(`Foto ${paso + 1} aceptada · calidad ${q.puntaje}%`, "ok");
      if (this.completo()) {
        this.camara.detener();
        this.estado("Rostro registrado con 5 capturas ✓", "ok");
      }
    } catch (e) {
      this.estado("No se pudo analizar la foto. Inténtalo de nuevo.", "error");
    } finally {
      this.pintar();
    }
  }

  // Muestra el escaneo del rostro y una etiqueta con la calidad de la foto.
  escaneo(det, q) {
    Rostro.dibujarEscaneo(this.$("lienzo"), this.camara.video, det, q.ok ? "#669BBC" : "#C1121F");
    const chip = this.$("chip");
    chip.hidden = false;
    chip.className = `chip-escaneo ${q.ok ? "" : "error"}`;
    chip.textContent = det ? `Calidad ${q.puntaje}%` : q.motivos[0];
    clearTimeout(this._t);
    this._t = setTimeout(() => { Rostro.limpiarEscaneo(this.$("lienzo")); chip.hidden = true; }, 1600);
  }

  detener() { this.camara.detener(); }
}
