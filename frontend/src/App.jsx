import React, { useEffect, useRef, useState } from 'react';
import {
  ShieldCheck,
  Upload,
  QrCode,
  FileCheck,
  Search,
  Lock,
  Building2,
  UserCheck,
  CheckCircle2,
  Info,
  Loader2,
  RefreshCcw,
  Fingerprint,
  ChevronRight,
  Database,
  XCircle,
} from 'lucide-react';

const API_BASE = import.meta.env.VITE_API_URL ?? '';

/** Bump when changing upload validation so you can confirm the browser loaded this bundle. */
const ISSUER_UPLOAD_BUILD_TAG = 'issuer-upload-v4';

const UQU_COLORS = {
  primary: '#006270',
  secondary: '#b3975a',
  accent: '#004b55',
  light: '#f8fafb',
  white: '#ffffff',
  text: '#1e293b',
};

/** Only these issuer uploads are supported (must match backend). */
const ISSUER_ALLOWED_EXT = new Set(['.pdf', '.png', '.jpg', '.jpeg', '.webp']);

const ISSUER_UNSUPPORTED_EXT_MSG =
  'Only PDF or image files are accepted here: .pdf, .png, .jpg, .jpeg, or .webp. Export Word to PDF (or use a phone scan as JPEG/PNG). Do not upload programs (.exe), text files, or unknown extensions.';

const ISSUER_EXE_MSG =
  'This is an executable program (.exe), not a document. Upload a PDF or a PNG/JPEG image of the certificate only.';

const ISSUER_NAME_KIND_MISMATCH_MSG =
  'The file content does not match the extension. For example, a .png must be a real PNG image. Export or rename the file correctly, then try again.';

const ISSUER_NO_EXT_BAD_CONTENT_MSG =
  'Could not detect a PDF or standard image in this file. Save as .pdf or use .png / .jpg / .jpeg, then upload again.';

/** Office / ZIP-first formats — must export to PDF for this tool. */
const ISSUER_OFFICE_EXT = new Set([
  '.doc',
  '.docx',
  '.xls',
  '.xlsx',
  '.ppt',
  '.pptx',
  '.rtf',
  '.odt',
  '.ods',
  '.odp',
]);

const ISSUER_OFFICE_REJECTION_MSG =
  'Word and Office files are not supported here. Export as PDF from Word (File -> Save As -> PDF), then upload that PDF — or upload a PNG/JPEG scan of the certificate. ZIP-based documents like .docx cannot be opened for signing.';

function sniffIssuerContentKind(buffer) {
  if (!buffer || buffer.byteLength < 4) return null;
  const v = new Uint8Array(buffer);
  if (v[0] === 0x25 && v[1] === 0x50 && v[2] === 0x44 && v[3] === 0x46) return 'pdf';
  if (v[0] === 0x89 && v[1] === 0x50 && v[2] === 0x4e && v[3] === 0x47) return 'png';
  if (v[0] === 0xff && v[1] === 0xd8 && v[2] === 0xff) return 'jpeg';
  if (
    buffer.byteLength >= 12 &&
    v[0] === 0x52 &&
    v[1] === 0x49 &&
    v[2] === 0x46 &&
    v[3] === 0x46 &&
    v[8] === 0x57 &&
    v[9] === 0x45 &&
    v[10] === 0x42 &&
    v[11] === 0x50
  )
    return 'webp';
  if (v[0] === 0x4d && v[1] === 0x5a) return 'exe';
  if (v[0] === 0x50 && v[1] === 0x4b && v[2] === 0x03 && v[3] === 0x04) return 'zip';
  if (
    buffer.byteLength >= 8 &&
    v[0] === 0xd0 &&
    v[1] === 0xcf &&
    v[2] === 0x11 &&
    v[3] === 0xe0 &&
    v[4] === 0xa1 &&
    v[5] === 0xb1 &&
    v[6] === 0x1a &&
    v[7] === 0xe1
  )
    return 'ole';
  return null;
}

function extToExpectedIssuerKind(ext) {
  if (ext === '.pdf') return 'pdf';
  if (ext === '.png') return 'png';
  if (ext === '.jpg' || ext === '.jpeg') return 'jpeg';
  if (ext === '.webp') return 'webp';
  return null;
}

function shortenHex(hex, head = 6, tail = 4) {
  if (!hex || hex.length <= head + tail + 3) return hex;
  return `${hex.slice(0, head)}...${hex.slice(-tail)}`;
}

async function readApiError(res) {
  try {
    const j = await res.json();
    if (typeof j.detail === 'string') return j.detail;
    if (Array.isArray(j.detail))
      return j.detail.map((x) => x.msg ?? JSON.stringify(x)).join('; ');
    return JSON.stringify(j.detail);
  } catch {
    return res.statusText || 'Request failed';
  }
}

function studentPayload(studentName, studentId, gpa) {
  const payload = {
    student_name: studentName.trim(),
    student_id: studentId.trim(),
    extra: {},
  };
  const g = (gpa ?? '').trim();
  if (g) payload.gpa = g;
  return JSON.stringify(payload);
}

const App = () => {
  const issuerInputRef = useRef(null);
  const verifyInputRef = useRef(null);

  const [activeTab, setActiveTab] = useState('university');
  const [step, setStep] = useState(1);
  const [isLoading, setIsLoading] = useState(false);

  const [pdfFile, setPdfFile] = useState(null);
  const [pdfFileName, setPdfFileName] = useState('');
  const [studentName, setStudentName] = useState('');
  const [studentId, setStudentId] = useState('');
  const [gpa, setGpa] = useState('');
  const [extractLoading, setExtractLoading] = useState(false);
  const [extractError, setExtractError] = useState(null);
  const [issuerPickError, setIssuerPickError] = useState(null);
  const [extractWarnings, setExtractWarnings] = useState([]);
  const [ocrConfidence, setOcrConfidence] = useState(null);
  const [ocrRawPreview, setOcrRawPreview] = useState('');
  const [dataConfirmed, setDataConfirmed] = useState(false);
  const [preview, setPreview] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);
  const [issueError, setIssueError] = useState(null);
  const [issuedPdfBlob, setIssuedPdfBlob] = useState(null);

  const [verifyResult, setVerifyResult] = useState(null);

  useEffect(() => {
    setDataConfirmed(false);
  }, [studentName, studentId, gpa, pdfFile]);

  useEffect(() => {
    if (activeTab !== 'university' || step !== 2 || !pdfFile) return undefined;

    const controller = new AbortController();

    async function runExtract() {
      setExtractLoading(true);
      setExtractError(null);
      setExtractWarnings([]);
      try {
        const fd = new FormData();
        fd.append('file', pdfFile, pdfFileName || 'certificate.bin');
        const res = await fetch(`${API_BASE}/api/extract`, {
          method: 'POST',
          body: fd,
          signal: controller.signal,
        });
        if (!res.ok) throw new Error(await readApiError(res));
        const data = await res.json();
        setStudentName(data.student_name || '');
        setStudentId(data.student_id || '');
        setGpa(data.gpa || '');
        setExtractWarnings(Array.isArray(data.warnings) ? data.warnings : []);
        setOcrConfidence(typeof data.confidence_avg === 'number' ? data.confidence_avg : null);
        setOcrRawPreview(data.ocr_raw_text || '');
      } catch (e) {
        if (e.name === 'AbortError') return;
        const raw = e.message ?? String(e);
        const network = /failed to fetch|networkerror|load failed/i.test(raw);
        setExtractError(
          network
            ? `${raw} — check that the API is running (e.g. uvicorn on port 8000) and you opened the site via the Vite dev server so /api is proxied.`
            : raw,
        );
        setExtractWarnings([]);
        setOcrConfidence(null);
        setOcrRawPreview('');
      } finally {
        setExtractLoading(false);
      }
    }

    runExtract();
    return () => controller.abort();
  }, [activeTab, step, pdfFile, pdfFileName]);

  useEffect(() => {
    if (activeTab !== 'university' || step !== 2 || !pdfFile) return undefined;
    if (extractLoading) {
      setPreviewLoading(false);
      return undefined;
    }
    if (!studentName.trim() || !studentId.trim()) {
      setPreview(null);
      setPreviewLoading(false);
      setPreviewError(null);
      return undefined;
    }

    const controller = new AbortController();

    async function run() {
      setPreviewLoading(true);
      setPreviewError(null);
      try {
        const fd = new FormData();
        fd.append('file', pdfFile, pdfFileName || 'certificate.pdf');
        fd.append('student_json', studentPayload(studentName, studentId, gpa));
        const res = await fetch(`${API_BASE}/api/preview`, {
          method: 'POST',
          body: fd,
          signal: controller.signal,
        });
        if (!res.ok) throw new Error(await readApiError(res));
        setPreview(await res.json());
      } catch (e) {
        if (e.name === 'AbortError') return;
        setPreview(null);
        setPreviewError(e.message ?? String(e));
      } finally {
        setPreviewLoading(false);
      }
    }

    run();
    return () => controller.abort();
  }, [
    activeTab,
    step,
    pdfFile,
    pdfFileName,
    studentName,
    studentId,
    gpa,
    extractLoading,
  ]);

  const resetIssuer = () => {
    setStep(1);
    setPdfFile(null);
    setPdfFileName('');
    setStudentName('');
    setStudentId('');
    setGpa('');
    setExtractLoading(false);
    setExtractError(null);
    setIssuerPickError(null);
    setExtractWarnings([]);
    setOcrConfidence(null);
    setOcrRawPreview('');
    setDataConfirmed(false);
    setPreview(null);
    setPreviewError(null);
    setIssueError(null);
    setIssuedPdfBlob(null);
    setIsLoading(false);
  };

  const resetVerifier = () => {
    setVerifyResult(null);
    setIsLoading(false);
  };

  const reset = () => {
    resetIssuer();
    resetVerifier();
  };

  const handleIssuerFileChange = async (e) => {
    const input = e.target;
    const f = input.files?.[0];
    input.value = '';
    if (!f) return;
    setIssueError(null);
    setIssuerPickError(null);

    const lower = f.name.toLowerCase();
    const dot = lower.lastIndexOf('.');
    const ext = dot >= 0 ? lower.slice(dot) : '';

    let head;
    try {
      head = await f.slice(0, 12).arrayBuffer();
    } catch {
      head = null;
    }

    const kind = sniffIssuerContentKind(head);
    const allowedKinds = new Set(['pdf', 'png', 'jpeg', 'webp']);

    if (ext && ISSUER_OFFICE_EXT.has(ext)) {
      setIssuerPickError(ISSUER_OFFICE_REJECTION_MSG);
      return;
    }
    if (kind === 'zip') {
      setIssuerPickError(ISSUER_OFFICE_REJECTION_MSG);
      return;
    }
    if (kind === 'ole') {
      setIssuerPickError(ISSUER_OFFICE_REJECTION_MSG);
      return;
    }
    if (kind === 'exe') {
      setIssuerPickError(ISSUER_EXE_MSG);
      return;
    }

    if (ext && !ISSUER_ALLOWED_EXT.has(ext)) {
      setIssuerPickError(ISSUER_UNSUPPORTED_EXT_MSG);
      return;
    }

    if (!ext) {
      if (!kind || !allowedKinds.has(kind)) {
        setIssuerPickError(ISSUER_NO_EXT_BAD_CONTENT_MSG);
        return;
      }
      setPdfFile(f);
      setPdfFileName(f.name);
      setStep(2);
      return;
    }

    const expectedKind = extToExpectedIssuerKind(ext);
    if (kind !== expectedKind) {
      if (kind === null || !allowedKinds.has(kind)) {
        setIssuerPickError(
          ext === '.pdf'
            ? 'This file is not a valid PDF (missing PDF header). Export or print to PDF, then upload.'
            : `This file is not a valid ${ext.replace('.', '').toUpperCase()} image. Re-save or export and try again.`,
        );
      } else {
        setIssuerPickError(ISSUER_NAME_KIND_MISMATCH_MSG);
      }
      return;
    }

    setPdfFile(f);
    setPdfFileName(f.name);
    setStep(2);
  };

  const handleIssuance = async () => {
    if (!pdfFile) {
      setIssueError('Please upload a certificate file first.');
      return;
    }
    setIsLoading(true);
    setIssueError(null);
    try {
      const fd = new FormData();
      fd.append('file', pdfFile, pdfFileName || 'certificate.pdf');
      fd.append('student_json', studentPayload(studentName, studentId, gpa));
      const res = await fetch(`${API_BASE}/api/issue`, { method: 'POST', body: fd });
      if (!res.ok) throw new Error(await readApiError(res));
      const blob = await res.blob();
      setIssuedPdfBlob(blob);
      setStep(3);
    } catch (err) {
      setIssueError(err.message ?? String(err));
    } finally {
      setIsLoading(false);
    }
  };

  const downloadProtected = () => {
    if (!issuedPdfBlob) return;
    const url = URL.createObjectURL(issuedPdfBlob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'certificate_signed.pdf';
    a.click();
    URL.revokeObjectURL(url);
  };

  const triggerVerifyPick = () => verifyInputRef.current?.click();

  const handleVerifyFile = async (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    const lowerName = file.name.toLowerCase();
    const dot = lowerName.lastIndexOf('.');
    const ext = dot >= 0 ? lowerName.slice(dot) : '';
    if (ext && ext !== '.pdf') {
      setVerifyResult({
        genuine: false,
        detail:
          'Unsupported file: verification only accepts PDF (.pdf). Files like .exe, .txt, or images are not supported.',
      });
      return;
    }
    setIsLoading(true);
    setVerifyResult(null);
    try {
      const fd = new FormData();
      fd.append('file', file, file.name);
      const res = await fetch(`${API_BASE}/api/verify`, { method: 'POST', body: fd });
      if (!res.ok) throw new Error(await readApiError(res));
      setVerifyResult(await res.json());
    } catch (err) {
      setVerifyResult({
        genuine: false,
        detail: err.message ?? String(err),
      });
    } finally {
      setIsLoading(false);
    }
  };

  const integrityLabel =
    verifyResult?.genuine === true
      ? '100% Match'
      : verifyResult?.genuine === false
        ? 'Mismatch / Invalid'
        : '';

  return (
    <div
      className="min-h-screen flex flex-col font-sans text-slate-900"
      dir="ltr"
      style={{ backgroundColor: UQU_COLORS.light }}
    >
      <input
        ref={issuerInputRef}
        type="file"
        accept="application/pdf,image/png,image/jpeg,.pdf,.png,.jpg,.jpeg"
        className="hidden"
        onChange={handleIssuerFileChange}
      />
      <input
        ref={verifyInputRef}
        type="file"
        accept="application/pdf,.pdf"
        className="hidden"
        onChange={handleVerifyFile}
      />

      <div className="h-2 w-full flex">
        <div className="h-full w-2/3" style={{ backgroundColor: UQU_COLORS.primary }} />
        <div className="h-full w-1/3" style={{ backgroundColor: UQU_COLORS.secondary }} />
      </div>

      <header className="shadow-lg text-white sticky top-0 z-50" style={{ backgroundColor: UQU_COLORS.primary }}>
        <div className="container mx-auto px-6 py-4 flex justify-between items-center">
          <div className="flex items-center gap-4">
            <div className="bg-white p-2 rounded-xl shadow-inner">
              <Building2 size={36} color={UQU_COLORS.primary} />
            </div>
            <div>
              <h1 className="text-2xl font-bold tracking-tight">Umm Al-Qura University</h1>
              <p className="text-xs opacity-80 font-light" style={{ color: UQU_COLORS.secondary }}>
                College of Computing - Cybersecurity Department
              </p>
            </div>
          </div>
          <div className="hidden md:flex flex-col items-end">
            <span className="text-sm font-semibold px-4 py-1 rounded-full bg-white/10 border border-white/20">
              SEC 3104 Advanced Cryptography
            </span>
          </div>
        </div>
      </header>

      <div className="relative overflow-hidden py-12 px-6 text-center bg-white border-b border-gray-100">
        <div className="absolute top-0 left-0 w-64 h-64 opacity-5 pointer-events-none transform -translate-x-20 -translate-y-20">
          <Building2 size={300} color={UQU_COLORS.primary} />
        </div>
        <h2 className="text-3xl font-black mb-2" style={{ color: UQU_COLORS.primary }}>
          Digital Signature-Based Verification System
        </h2>
        <p className="text-slate-500 max-w-2xl mx-auto">
          An advanced framework utilizing cryptographic binding between visual layout and textual content to ensure the
          integrity of academic documents.
        </p>
      </div>

      <main className="flex-grow container mx-auto px-4 py-8">
        <div className="max-w-4xl mx-auto">
          <div className="flex bg-white rounded-2xl shadow-xl mb-10 p-2 border border-gray-100">
            <button
              type="button"
              onClick={() => {
                setActiveTab('university');
                resetIssuer();
              }}
              className={`flex-1 flex items-center justify-center gap-3 py-4 px-6 rounded-xl transition-all duration-300 ${
                activeTab === 'university'
                  ? 'text-white shadow-lg scale-[1.02]'
                  : 'text-slate-400 hover:text-slate-600 hover:bg-slate-50'
              }`}
              style={activeTab === 'university' ? { backgroundColor: UQU_COLORS.primary } : {}}
            >
              <Building2 size={22} />
              <span className="font-bold text-lg">University Portal (Issuer)</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setActiveTab('employer');
                resetVerifier();
              }}
              className={`flex-1 flex items-center justify-center gap-3 py-4 px-6 rounded-xl transition-all duration-300 ${
                activeTab === 'employer'
                  ? 'text-white shadow-lg scale-[1.02]'
                  : 'text-slate-400 hover:text-slate-600 hover:bg-slate-50'
              }`}
              style={activeTab === 'employer' ? { backgroundColor: UQU_COLORS.secondary } : {}}
            >
              <UserCheck size={22} />
              <span className="font-bold text-lg">Verifier Portal (Employer)</span>
            </button>
          </div>

          <div className="bg-white rounded-3xl shadow-2xl overflow-hidden border border-gray-50 relative">
            <div
              className="absolute top-0 right-0 w-32 h-32 opacity-10 pointer-events-none transform translate-x-10 -translate-y-10 rounded-full"
              style={{ backgroundColor: UQU_COLORS.secondary }}
            />

            {activeTab === 'university' && (
              <div className="p-10">
                <div className="flex justify-between items-center mb-10">
                  <div className="flex items-center gap-4">
                    <div
                      className="w-12 h-12 rounded-2xl flex items-center justify-center shadow-md"
                      style={{ backgroundColor: `${UQU_COLORS.primary}15` }}
                    >
                      <Fingerprint size={28} style={{ color: UQU_COLORS.primary }} />
                    </div>
                    <h3 className="text-2xl font-bold" style={{ color: UQU_COLORS.primary }}>
                      Issue Secured Document
                    </h3>
                  </div>
                  <div className="flex gap-2">
                    {[1, 2, 3].map((i) => (
                      <div
                        key={i}
                        className={`h-2 w-8 rounded-full transition-all duration-500 ${
                          step >= i ? 'w-12' : 'bg-slate-100'
                        }`}
                        style={step >= i ? { backgroundColor: UQU_COLORS.secondary } : {}}
                      />
                    ))}
                  </div>
                </div>

                {step === 1 && (
                  <div className="animate-in fade-in slide-in-from-bottom-4 duration-500 space-y-4">
                    {issuerPickError && (
                      <div
                        className="rounded-2xl border px-4 py-3 text-sm font-medium text-red-800 bg-red-50 border-red-200"
                        role="alert"
                      >
                        {issuerPickError}
                      </div>
                    )}
                    <div
                      role="button"
                      tabIndex={0}
                      onClick={() => issuerInputRef.current?.click()}
                      onKeyDown={(ke) => {
                        if (ke.key === 'Enter' || ke.key === ' ') {
                          ke.preventDefault();
                          issuerInputRef.current?.click();
                        }
                      }}
                      className="group relative border-2 border-dashed border-slate-200 rounded-3xl p-16 text-center hover:border-teal-500 transition-all cursor-pointer bg-slate-50/50"
                    >
                      <div className="mx-auto w-20 h-20 bg-white rounded-2xl flex items-center justify-center shadow-sm mb-6 group-hover:scale-110 transition-transform duration-300">
                        <Upload size={32} style={{ color: UQU_COLORS.secondary }} />
                      </div>
                      <h4 className="text-xl font-bold text-slate-700 mb-2">Upload Certificate Template</h4>
                      <p className="text-sm text-slate-400 mb-8 max-w-md mx-auto">
                        Upload a <strong>PDF</strong> or a clear <strong>PNG/JPEG</strong> scan of the certificate.
                        Arabic + English OCR runs automatically; review fields before signing. Page 1 (or the image)
                        drives the layout fingerprint (pHash).
                      </p>
                      <span
                        className="inline-block px-10 py-3 rounded-full text-white font-bold transition-transform active:scale-95 shadow-lg pointer-events-none"
                        style={{ backgroundColor: UQU_COLORS.primary }}
                      >
                        Choose File
                      </span>
                    </div>
                  </div>
                )}

                {step === 2 && (
                  <div className="space-y-8 animate-in fade-in duration-500">
                    <div
                      className="rounded-2xl border px-4 py-3 text-sm"
                      style={{
                        borderColor: `${UQU_COLORS.primary}33`,
                        backgroundColor: `${UQU_COLORS.primary}08`,
                        color: UQU_COLORS.primary,
                      }}
                    >
                      {extractLoading ? (
                        <span className="flex items-center gap-2 font-semibold">
                          <Loader2 className="animate-spin shrink-0" size={18} />
                          Running OCR (Arabic + English) — extracting name, ID, and GPA…
                        </span>
                      ) : extractError ? (
                        <span className="text-red-700 font-medium">
                          <strong className="font-semibold">Could not read this file for automatic extraction:</strong>{' '}
                          {extractError}{' '}
                          <span className="text-red-800/90">
                            You can still type name, ID, and GPA manually if you are using a supported PDF or image.
                          </span>
                        </span>
                      ) : (
                        <span className="font-medium">
                          OCR finished
                          {ocrConfidence != null && (
                            <span className="opacity-80"> — avg. confidence {ocrConfidence.toFixed(2)}</span>
                          )}
                          . Correct any mistakes below; SHA-256 uses normalized values after your edits.
                        </span>
                      )}
                    </div>

                    {extractWarnings.length > 0 && (
                      <ul className="text-xs text-amber-900 bg-amber-50 border border-amber-100 rounded-xl px-4 py-3 space-y-1 list-disc list-inside">
                        {extractWarnings.map((w, i) => (
                          <li key={`${i}-${w.slice(0, 48)}`}>{w}</li>
                        ))}
                      </ul>
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
                      <label className="block">
                        <span className="text-xs font-bold text-slate-400 uppercase tracking-wider">Student Name</span>
                        <input
                          value={studentName}
                          onChange={(e) => setStudentName(e.target.value)}
                          dir="auto"
                          className="mt-1 w-full rounded-xl border border-slate-200 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-teal-600/30"
                        />
                      </label>
                      <label className="block">
                        <span className="text-xs font-bold text-slate-400 uppercase tracking-wider">Student ID</span>
                        <input
                          value={studentId}
                          onChange={(e) => setStudentId(e.target.value)}
                          className="mt-1 w-full rounded-xl border border-slate-200 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-teal-600/30"
                        />
                      </label>
                      <label className="block">
                        <span className="text-xs font-bold text-slate-400 uppercase tracking-wider">GPA (optional)</span>
                        <input
                          value={gpa}
                          onChange={(e) => setGpa(e.target.value)}
                          placeholder="e.g. 3.85"
                          className="mt-1 w-full rounded-xl border border-slate-200 px-4 py-3 text-sm font-medium outline-none focus:ring-2 focus:ring-teal-600/30"
                        />
                      </label>
                    </div>
                    {pdfFileName && (
                      <p className="text-xs text-slate-500">
                        Selected file: <span className="font-semibold text-slate-700">{pdfFileName}</span>
                      </p>
                    )}

                    <div className="grid grid-cols-1 md:grid-cols-2 gap-8">
                      <div className="p-6 bg-white rounded-2xl border border-slate-100 shadow-sm hover:shadow-md transition-shadow">
                        <div className="flex items-center gap-2 mb-4">
                          <FileCheck size={18} style={{ color: UQU_COLORS.secondary }} />
                          <h4 className="font-bold text-slate-700">Extracted Data (T-Hash)</h4>
                        </div>
                        <div className="space-y-3">
                          <div className="flex justify-between gap-3 p-2 bg-slate-50 rounded-lg text-sm">
                            <span className="text-slate-400 shrink-0">Student Name:</span>
                            <span className="font-bold text-slate-700 text-end break-words" dir="auto">
                              {studentName || '—'}
                            </span>
                          </div>
                          <div className="flex justify-between p-2 bg-slate-50 rounded-lg text-sm">
                            <span className="text-slate-400">Student ID:</span>
                            <span className="font-bold text-slate-700">{studentId || '—'}</span>
                          </div>
                          <div className="flex justify-between p-2 bg-slate-50 rounded-lg text-sm">
                            <span className="text-slate-400">GPA:</span>
                            <span className="font-bold text-slate-700">{gpa.trim() ? gpa.trim() : '—'}</span>
                          </div>
                          <div className="flex justify-between p-2 bg-slate-50 rounded-lg text-sm text-[10px] gap-2">
                            <span className="text-slate-400 shrink-0">SHA-256 Digest:</span>
                            <code className="text-teal-700 break-all text-right">
                              {extractLoading ? (
                                <span className="text-slate-400">Waiting for OCR…</span>
                              ) : previewLoading || !preview ? (
                                <span className="text-slate-400">Computing…</span>
                              ) : (
                                shortenHex(preview.text_sha256)
                              )}
                            </code>
                          </div>
                        </div>
                      </div>
                      <div className="p-6 bg-white rounded-2xl border border-slate-100 shadow-sm hover:shadow-md transition-shadow">
                        <div className="flex items-center gap-2 mb-4">
                          <ShieldCheck size={18} style={{ color: UQU_COLORS.secondary }} />
                          <h4 className="font-bold text-slate-700">Visual Fingerprint (pHash)</h4>
                        </div>
                        <div className="flex flex-col items-center justify-center min-h-[6rem] border-2 border-dotted border-teal-100 rounded-xl bg-teal-50/20 px-2">
                          {previewLoading ? (
                            <div className="flex gap-1 mb-2">
                              {[1, 2, 3, 4, 5, 6].map((i) => (
                                <div
                                  key={i}
                                  className="w-2 h-4 bg-teal-700 rounded-sm opacity-60 animate-pulse"
                                  style={{ animationDelay: `${i * 100}ms` }}
                                />
                              ))}
                            </div>
                          ) : previewError ? (
                            <p className="text-xs text-red-600 text-center font-medium">{previewError}</p>
                          ) : preview ? (
                            <code className="text-[11px] text-teal-800 font-mono font-bold tracking-wider break-all text-center">
                              {preview.layout_phash}
                            </code>
                          ) : (
                            <p className="text-[10px] text-slate-400 font-mono font-bold">—</p>
                          )}
                          {!previewLoading && preview && !previewError && (
                            <p className="text-[10px] text-teal-600 font-mono font-bold tracking-widest mt-2">
                              STABILITY VERIFIED
                            </p>
                          )}
                        </div>
                        <p className="text-[10px] text-slate-400 mt-4 italic text-center">
                          T-Hash is bound with layout pHash using AES-GCM; the bundle is RSA-signed.
                        </p>
                      </div>
                    </div>

                    {ocrRawPreview && (
                      <details className="rounded-xl border border-slate-200 bg-slate-50/80 px-4 py-2 text-xs text-slate-600">
                        <summary className="cursor-pointer font-semibold text-slate-700 py-2">
                          Raw OCR text (debug)
                        </summary>
                        <pre className="whitespace-pre-wrap font-mono text-[11px] mt-2 max-h-48 overflow-y-auto">
                          {ocrRawPreview}
                        </pre>
                      </details>
                    )}

                    <label className="flex items-start gap-3 cursor-pointer select-none rounded-xl border border-slate-200 bg-white px-4 py-3">
                      <input
                        type="checkbox"
                        className="mt-1"
                        checked={dataConfirmed}
                        onChange={(e) => setDataConfirmed(e.target.checked)}
                      />
                      <span className="text-sm text-slate-600">
                        I confirm the extracted data is correct after review (including Arabic spelling and digits).
                        The SHA-256 digest will lock these normalized fields into the signed binding.
                      </span>
                    </label>

                    {issueError && (
                      <div className="rounded-xl bg-red-50 border border-red-100 px-4 py-3 text-sm text-red-800">
                        {issueError}
                      </div>
                    )}

                    <button
                      type="button"
                      onClick={handleIssuance}
                      disabled={
                        isLoading ||
                        extractLoading ||
                        previewLoading ||
                        !!previewError ||
                        !preview ||
                        !dataConfirmed ||
                        !studentName.trim() ||
                        !studentId.trim()
                      }
                      className="w-full py-5 rounded-2xl text-white font-black text-xl shadow-xl flex items-center justify-center gap-4 transition-all active:scale-[0.98] disabled:opacity-50"
                      style={{ backgroundColor: UQU_COLORS.primary }}
                    >
                      {isLoading ? <Loader2 className="animate-spin" size={24} /> : <Lock size={24} />}
                      {isLoading ? 'Binding & Signing Payload…' : 'Digitally Sign Document'}
                    </button>
                  </div>
                )}

                {step === 3 && (
                  <div className="text-center py-10 animate-in zoom-in-95 duration-500">
                    <div className="relative inline-block mb-8">
                      <div className="absolute -inset-4 bg-teal-50 rounded-full animate-ping opacity-20" />
                      <div className="relative p-8 bg-white border-8 border-slate-50 rounded-3xl shadow-2xl">
                        <QrCode size={180} style={{ color: UQU_COLORS.primary }} />
                        <div className="absolute top-0 right-0 transform translate-x-1/2 -translate-y-1/2 bg-amber-500 p-2 rounded-full shadow-lg">
                          <CheckCircle2 size={24} color="white" />
                        </div>
                      </div>
                    </div>
                    <h4 className="text-3xl font-black mb-4" style={{ color: UQU_COLORS.primary }}>
                      Signing Successful
                    </h4>
                    <p className="text-slate-500 mb-10 max-w-md mx-auto leading-relaxed">
                      The PDF now includes an embedded proof file and a QR code in the bottom-right clear area of
                      page 1. Layout checks ignore that pocket so the signature stays valid. Download the signed PDF
                      from the backend response.
                    </p>

                    <div className="flex flex-col sm:flex-row gap-4 justify-center items-center">
                      <button
                        type="button"
                        onClick={downloadProtected}
                        disabled={!issuedPdfBlob}
                        className="w-full sm:w-auto px-12 py-4 text-white rounded-2xl font-bold shadow-xl flex items-center justify-center gap-2 disabled:opacity-50"
                        style={{ backgroundColor: UQU_COLORS.primary }}
                      >
                        <Upload size={20} className="rotate-180" /> Download Protected File
                      </button>
                      <button
                        type="button"
                        onClick={resetIssuer}
                        className="w-full sm:w-auto px-12 py-4 bg-slate-100 text-slate-500 rounded-2xl font-bold hover:bg-slate-200 transition-colors"
                      >
                        Issue New Document
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {activeTab === 'employer' && (
              <div className="p-10">
                <div className="flex items-center gap-4 mb-10">
                  <div
                    className="w-12 h-12 rounded-2xl flex items-center justify-center shadow-md"
                    style={{ backgroundColor: `${UQU_COLORS.secondary}20` }}
                  >
                    <Search size={28} style={{ color: UQU_COLORS.secondary }} />
                  </div>
                  <h3 className="text-2xl font-bold" style={{ color: UQU_COLORS.primary }}>
                    Verify Document Authenticity
                  </h3>
                </div>

                {!verifyResult && !isLoading && (
                  <div className="space-y-8 text-center py-12 animate-in fade-in duration-500">
                    <div className="mx-auto w-28 h-28 bg-amber-50 rounded-full flex items-center justify-center mb-6 border-4 border-white shadow-xl relative">
                      <QrCode size={48} style={{ color: UQU_COLORS.secondary }} />
                      <div className="absolute -bottom-2 -right-2 bg-teal-700 p-2 rounded-full shadow-md">
                        <ShieldCheck size={20} color="white" />
                      </div>
                    </div>
                    <div>
                      <h4 className="text-2xl font-black mb-2">Ready for Verification</h4>
                      <p className="text-slate-400 text-sm max-w-sm mx-auto">
                        Upload the signed PDF issued by the university portal. The API reads the embedded proof and
                        verifies RSA + AES binding against page‑1 artwork (excluding the QR pocket).
                      </p>
                    </div>

                    <button
                      type="button"
                      onClick={triggerVerifyPick}
                      className="px-12 py-5 text-white rounded-3xl font-black text-lg shadow-2xl transition-all active:scale-95 flex items-center gap-4 mx-auto"
                      style={{ backgroundColor: UQU_COLORS.secondary }}
                    >
                      <Upload size={24} /> Upload PDF to Verify
                    </button>
                  </div>
                )}

                {isLoading && (
                  <div className="py-24 text-center">
                    <div className="relative inline-block mb-8">
                      <div className="w-24 h-24 border-8 border-teal-50 border-t-teal-600 rounded-full animate-spin" />
                      <div className="absolute inset-0 flex items-center justify-center">
                        <Lock size={32} className="text-teal-800" />
                      </div>
                    </div>
                    <h4 className="text-xl font-bold text-slate-700">Verifying Digital Signature…</h4>
                    <p className="text-sm text-slate-400 mt-2">
                      Performing RSA verification using UQU&apos;s public key and comparing layout pHash consistency.
                    </p>
                  </div>
                )}

                {verifyResult && verifyResult.genuine === true && !isLoading && (
                  <div className="animate-in zoom-in-95 duration-500">
                    <div className="bg-teal-50/30 border-2 border-teal-100 rounded-3xl p-10 text-center">
                      <div className="mx-auto w-24 h-24 bg-teal-600 rounded-full flex items-center justify-center mb-8 shadow-2xl shadow-teal-200">
                        <CheckCircle2 size={48} className="text-white" />
                      </div>
                      <h4 className="text-4xl font-black text-teal-800 mb-3">Verification Success</h4>
                      <p className="text-teal-600 font-bold mb-10 text-lg">{verifyResult.detail}</p>

                      <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-10">
                        {[
                          { label: 'Issuing Authority', val: 'Umm Al-Qura University', icon: Building2 },
                          { label: 'Signature Status', val: 'RSA Validated', icon: ShieldCheck },
                          { label: 'Integrity Check', val: integrityLabel, icon: Fingerprint },
                        ].map((item, idx) => (
                          <div
                            key={idx}
                            className="bg-white p-5 rounded-2xl shadow-sm border border-teal-50 flex flex-col items-center"
                          >
                            <item.icon size={20} className="mb-2 text-teal-600 opacity-60" />
                            <span className="text-[10px] uppercase font-black text-slate-300 mb-1 tracking-widest">
                              {item.label}
                            </span>
                            <span className="text-sm font-bold text-slate-700">{item.val}</span>
                          </div>
                        ))}
                      </div>

                      <button
                        type="button"
                        onClick={resetVerifier}
                        className="flex items-center gap-3 mx-auto text-slate-400 hover:text-teal-700 font-bold transition-all p-3 hover:bg-white rounded-xl"
                      >
                        <RefreshCcw size={18} /> Run Another Check
                      </button>
                    </div>
                  </div>
                )}

                {verifyResult && verifyResult.genuine === false && !isLoading && (
                  <div className="animate-in zoom-in-95 duration-500">
                    <div className="bg-red-50/40 border-2 border-red-100 rounded-3xl p-10 text-center">
                      <div className="mx-auto w-24 h-24 bg-red-600 rounded-full flex items-center justify-center mb-8 shadow-xl shadow-red-200">
                        <XCircle size={48} className="text-white" />
                      </div>
                      <h4 className="text-3xl font-black text-red-900 mb-3">Verification Failed</h4>
                      <p className="text-red-800 font-medium mb-8 max-w-lg mx-auto">{verifyResult.detail}</p>
                      <button
                        type="button"
                        onClick={resetVerifier}
                        className="flex items-center gap-3 mx-auto text-slate-500 hover:text-red-700 font-bold transition-all p-3 hover:bg-white rounded-xl"
                      >
                        <RefreshCcw size={18} /> Try Again
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>

          <div className="mt-16 bg-slate-900 rounded-3xl p-10 text-white relative overflow-hidden">
            <div className="absolute top-0 left-0 w-full h-full opacity-10 pointer-events-none">
              <div className="absolute top-10 left-10">
                <Database size={100} />
              </div>
              <div className="absolute bottom-10 right-10">
                <Lock size={120} />
              </div>
            </div>
            <div className="relative z-10 grid grid-cols-1 md:grid-cols-2 gap-12 items-center">
              <div>
                <h5 className="text-2xl font-bold mb-6 flex items-center gap-3" style={{ color: UQU_COLORS.secondary }}>
                  <Info size={24} /> Why This System?
                </h5>
                <div className="space-y-4">
                  {[
                    'Absolute protection against forgery using SHA-256',
                    'Unique RSA-2048 signing process',
                    'Decentralized verification (offline-ready PDF attachments)',
                    'Cross-link binding between text and layout',
                  ].map((text, i) => (
                    <div key={i} className="flex items-start gap-3">
                      <ChevronRight size={18} style={{ color: UQU_COLORS.secondary }} className="mt-1 shrink-0" />
                      <p className="text-sm text-slate-300">{text}</p>
                    </div>
                  ))}
                </div>
              </div>
              <div className="bg-white/5 p-6 rounded-2xl border border-white/10">
                <h6 className="font-bold mb-4 text-sm text-slate-400 uppercase tracking-widest text-center">
                  Development Team - SEC 3104
                </h6>
                <div className="grid grid-cols-2 gap-3">
                  {[
                    'Fatmah Al-Husieen',
                    'Hannan Al-Sheikh',
                    'Hind Al-Qurashi',
                    'Reham Al-Zahrani',
                    'Wafa Al-Awadhi',
                  ].map((name) => (
                    <div
                      key={name}
                      className="p-3 bg-white/5 rounded-xl text-[11px] font-medium text-center hover:bg-white/10 transition-colors"
                    >
                      {name}
                    </div>
                  ))}
                </div>
                <div className="mt-6 flex items-center justify-center gap-2 text-[10px] text-slate-500">
                  <span>Supervised by:</span>
                  <span className="text-white font-bold">Dr. Shorouq Al-Ansari</span>
                </div>
              </div>
            </div>
          </div>
        </div>
      </main>

      <footer className="py-12 px-6 border-t border-slate-200 text-center">
        <div className="container mx-auto">
          <div className="flex justify-center items-center gap-3 mb-6">
            <Building2 size={24} className="text-slate-300" />
            <div className="h-6 w-px bg-slate-200" />
            <p className="text-sm font-bold text-slate-400">UQU Document Security Framework</p>
          </div>
          <p className="text-[10px] text-slate-400 mb-2 max-w-md mx-auto">
            Developed as an advanced research model for the Cybersecurity Department. All rights reserved © 2026
          </p>
          <p className="text-[10px] text-slate-500 mb-6 font-mono" title="If this does not match after refresh, the browser is loading an old bundle.">
            UI build: {ISSUER_UPLOAD_BUILD_TAG}
          </p>
          <div className="flex justify-center gap-8 text-[11px] font-bold text-slate-400 uppercase tracking-widest">
            <a href="#" className="hover:text-teal-700 transition-colors">
              Privacy
            </a>
            <a href="#" className="hover:text-teal-700 transition-colors">
              Policy
            </a>
            <a href="#" className="hover:text-teal-700 transition-colors">
              UQU Portal
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
};

export default App;
