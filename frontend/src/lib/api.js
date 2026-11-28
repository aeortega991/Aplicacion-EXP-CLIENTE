import axios from "axios";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
export const API = `${BACKEND_URL}/api`;

const api = axios.create({ baseURL: API });

api.interceptors.request.use((config) => {
  const token = localStorage.getItem("fleet_token");
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

export const formatApiError = (err) => {
  const d = err?.response?.data?.detail;
  if (!d) return err?.message || "Error inesperado";
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e) => e?.msg || JSON.stringify(e)).join(" ");
  return String(d);
};

export const money = (n) => {
  const val = Number(n || 0);
  return new Intl.NumberFormat("es-EC", { style: "currency", currency: "USD", minimumFractionDigits: 2 }).format(val);
};

export const numberFmt = (n) => new Intl.NumberFormat("es-EC").format(Number(n || 0));

export default api;

/** Descarga y validación compartida de actas PDF. */
export const pdfErrorMessage = async (err) => {
  const body = err?.response?.data;
  if (body instanceof Blob) {
    try {
      const parsed = JSON.parse(await body.text());
      if (typeof parsed?.detail === "string") return parsed.detail;
    } catch (_) { /* Respuesta no JSON */ }
  }
  return formatApiError(err);
};

export const savePdfBlob = async (data, filename) => {
  if (!(data instanceof Blob) || !(await data.slice(0, 5).text()).startsWith("%PDF-")) {
    throw new Error("El servidor no devolvió un archivo PDF válido");
  }
  const url = window.URL.createObjectURL(data);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    window.setTimeout(() => window.URL.revokeObjectURL(url), 5000);
  }
};
