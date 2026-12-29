import { useEffect, useRef, useState } from "react";
import { Camera, Check, Loader2, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { toast } from "sonner";

// OCR ejecutado localmente en el navegador. Se descarga la librería/modelo al usar
// la cámara por primera vez; no se envían fotos al backend ni a una API OCR.
// Se carga bajo demanda para no aumentar el peso inicial de Vehículos.
const OCR_URL = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js";
let sdkPromise;
const loadOCR = () => {
  if (window.Tesseract?.createWorker) return Promise.resolve(window.Tesseract);
  if (!sdkPromise) {
    sdkPromise = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      script.src = OCR_URL;
      script.crossOrigin = "anonymous";
      script.onload = () => window.Tesseract?.createWorker
        ? resolve(window.Tesseract) : reject(new Error("No se pudo cargar el lector OCR"));
      script.onerror = () => reject(new Error("No se pudo cargar el lector OCR. Comprueba la conexión."));
      document.head.appendChild(script);
    }).catch((error) => { sdkPromise = null; throw error; });
  }
  return sdkPromise;
};

// Busca cifras plausibles en las líneas reconocidas. No presupone etiquetas
// ODO, TRIP ni un diseño de tablero. Nunca elige automáticamente un candidato.
export const kilometrajeCandidates = (text) => {
  const results = new Set();
  for (const line of String(text || "").split(/\r?\n/)) {
    const tokens = line.match(/(?<!\d)(?:\d{4,9}|\d{1,3}(?:[., ]\d{3}){1,2})(?!\d)/g) || [];
    for (const token of tokens) {
      const digits = token.replace(/\D/g, "");
      const value = Number(digits);
      if (digits.length >= 4 && digits.length <= 9 && Number.isSafeInteger(value) && value > 0) {
        results.add(String(value));
      }
    }
  }
  return [...results].sort((a, b) => Number(b) - Number(a));
};

export const validKilometraje = (raw) => {
  const value = Number(raw);
  return String(raw ?? "").trim() !== "" && Number.isFinite(value) && Number.isInteger(value)
    && value >= 0 && value <= 999999999;
};

export function OdometroOCR({ onConfirm, onPhotoSelected, minKm = null, disabled = false, testId = "odometro" }) {
  const inputRef = useRef(null);
  const workerRef = useRef(null);
  const previewRef = useRef("");
  const alive = useRef(true);
  const [preview, setPreview] = useState("");
  const [reading, setReading] = useState(false);
  const [candidates, setCandidates] = useState([]);
  const [chosen, setChosen] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
      if (previewRef.current) URL.revokeObjectURL(previewRef.current);
      if (workerRef.current) workerRef.current.terminate().catch(() => {});
    };
  }, []);

  const onFile = async (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (!file.type.startsWith("image/") || file.size > 8 * 1024 * 1024) {
      toast.error("Selecciona una fotografía de máximo 8 MB.");
      return;
    }
    onPhotoSelected?.();
    if (previewRef.current) URL.revokeObjectURL(previewRef.current);
    const url = URL.createObjectURL(file);
    previewRef.current = url;
    setPreview(url);
    setChosen("");
    setCandidates([]);
    setNotice("");
    setReading(true);
    try {
      const OCR = await loadOCR();
      if (!alive.current) return;
      const worker = await OCR.createWorker("eng", 1);
      workerRef.current = worker;
      await worker.setParameters({ tessedit_char_whitelist: "0123456789 .,", preserve_interword_spaces: "1" });
      const result = await worker.recognize(file);
      if (!alive.current) return;
      const options = kilometrajeCandidates(result.data?.text);
      setCandidates(options);
      if (!options.length) setNotice("No se identificó una cifra confiable. Puedes volver a fotografiar el tablero o ingresar los KM manualmente.");
      else setNotice("Comprueba la fotografía y selecciona el kilometraje TOTAL. Otros números del tablero pueden aparecer en los resultados.");
    } catch (err) {
      if (alive.current) setNotice(err?.message || "No se pudo leer la fotografía. Introduce los KM manualmente.");
    } finally {
      if (workerRef.current) {
        await workerRef.current.terminate().catch(() => {});
        workerRef.current = null;
      }
      if (alive.current) setReading(false);
    }
  };

  const confirm = () => {
    if (!validKilometraje(chosen)) return toast.error("Confirma un kilometraje entero válido.");
    if (minKm !== null && minKm !== undefined && Number(chosen) < Number(minKm)) {
      return toast.error(`El kilometraje no puede ser inferior a ${minKm} km.`);
    }
    onConfirm(String(Number(chosen)));
    toast.success("Kilometraje confirmado. Revisa los demás datos y guarda el viaje.");
  };

  return (
    <div className="space-y-2 rounded-md border border-neutral-200 p-3" data-testid={testId}>
      <input ref={inputRef} type="file" accept="image/*" capture="environment"
        className="sr-only" aria-label="Fotografía del odómetro" onChange={onFile} disabled={reading || disabled} />
      <Button type="button" variant="outline" disabled={reading || disabled}
        onClick={() => inputRef.current?.click()} className="gap-2">
        {reading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Camera className="h-4 w-4" />}
        {reading ? "Leyendo tablero…" : "Fotografiar odómetro"}
      </Button>
      <p className="text-xs text-neutral-500">Enfoca el kilometraje total. Puedes corregirlo manualmente; no se guarda sin confirmar.</p>
      {preview && <img src={preview} alt="Fotografía capturada del tablero" className="max-h-52 w-full object-contain rounded border" />}
      {notice && <p className="text-xs text-amber-800" role="status">{notice}</p>}
      {candidates.length > 0 && (
        <div className="flex flex-wrap gap-2" data-testid={`${testId}-candidates`}>
          {candidates.map((value) => (
            <Button key={value} type="button" variant={chosen === value ? "default" : "outline"}
              size="sm" onClick={() => setChosen(value)} disabled={disabled || reading}>
              {Number(value).toLocaleString("es-EC")} km
            </Button>
          ))}
        </div>
      )}
      {preview && !reading && (
        <div className="flex flex-wrap items-end gap-2">
          <div className="space-y-1 flex-1 min-w-32">
            <label className="text-xs font-medium" htmlFor={`${testId}-confirm`}>Kilometraje a confirmar</label>
            <Input id={`${testId}-confirm`} type="number" step="1" min={minKm ?? 0} max="999999999"
              value={chosen} onChange={(e) => setChosen(e.target.value)} placeholder="KM totales" />
          </div>
          <Button type="button" onClick={confirm} disabled={!validKilometraje(chosen) || disabled}>
            <Check className="mr-1 h-4 w-4" /> Confirmar KM
          </Button>
          <Button type="button" variant="outline" onClick={() => inputRef.current?.click()}>
            <RotateCcw className="mr-1 h-4 w-4" /> Repetir
          </Button>
        </div>
      )}
    </div>
  );
}
