'use client';

import { useState, useRef, useEffect, ChangeEvent } from 'react';
import axios from 'axios';
import ImageCropModal from '../components/ImageCropModal';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://127.0.0.1:8000';

interface TelegramWebApp {
  ready: () => void;
  expand: () => void;
  close: () => void;
  initData?: string;
  colorScheme?: 'light' | 'dark';
  initDataUnsafe?: {
    user?: {
      first_name?: string;
      username?: string;
    };
  };
  HapticFeedback?: {
    impactOccurred: (style: 'light' | 'medium' | 'heavy' | 'rigid' | 'soft') => void;
    notificationOccurred: (type: 'error' | 'success' | 'warning') => void;
  };
  sendData?: (data: string) => void;
  onEvent?: (eventType: string, callback: () => void) => void;
  offEvent?: (eventType: string, callback: () => void) => void;
}

declare global {
  interface Window {
    Telegram?: {
      WebApp?: TelegramWebApp;
    };
  }
}

type Step = 'input' | 'review' | 'result';

function CameraIcon({ className = "w-4 h-4" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z" />
      <circle cx="12" cy="13" r="3" />
    </svg>
  );
}

function CropIcon({ className = "w-3.5 h-3.5" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M6 2v14a2 2 0 0 0 2 2h14" />
      <path d="M18 22V8a2 2 0 0 0-2-2H2" />
    </svg>
  );
}

function EditIcon({ className = "w-3.5 h-3.5" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" />
    </svg>
  );
}

function SwapIcon({ className = "w-3.5 h-3.5" }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="m16 3 4 4-4 4" />
      <path d="M20 7H4" />
      <path d="m8 21-4-4 4-4" />
      <path d="M4 17h16" />
    </svg>
  );
}

function SpinnerIcon({ className = "w-4 h-4" }: { className?: string }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
      <circle cx="12" cy="12" r="10" strokeOpacity="0.25" />
      <path d="M12 2a10 10 0 0 1 10 10" strokeLinecap="round" />
    </svg>
  );
}

export default function TelegramMiniApp() {
  const [isDark, setIsDark] = useState(false);
  const [inTelegram, setInTelegram] = useState(false);
  const [initData, setInitData] = useState('');
  const [userName, setUserName] = useState<string | null>(null);

  const [step, setStep] = useState<Step>('input');
  const [sourceLang, setSourceLang] = useState("Ge'ez");
  const [targetLang, setTargetLang] = useState("Amharic");

  const [extractedText, setExtractedText] = useState("");
  const [outputText, setOutputText] = useState("");
  const [ocrLoading, setOcrLoading] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [statusMessage, setStatusMessage] = useState("");
  const [copied, setCopied] = useState(false);
  const [submittingAction, setSubmittingAction] = useState<'send' | 'save' | null>(null);
  const [actionFeedback, setActionFeedback] = useState('');

  // Image & cropping state — keep originalFile so the user can re-crop if OCR missed something
  const [originalFile, setOriginalFile] = useState<File | null>(null);
  const [cropImageSrc, setCropImageSrc] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let cleanup: (() => void) | undefined;
    let pollTimer: ReturnType<typeof setInterval> | undefined;

    const initWebApp = () => {
      const tg = window.Telegram?.WebApp;
      if (!tg) return false;

      setInTelegram(true);
      setInitData(tg.initData || '');
      tg.ready();
      tg.expand();

      const syncTheme = () => {
        if (tg.colorScheme) {
          setIsDark(tg.colorScheme === 'dark');
        }
      };
      syncTheme();

      const first = tg.initDataUnsafe?.user?.first_name;
      if (first) setUserName(first);

      tg.onEvent?.('themeChanged', syncTheme);
      cleanup = () => {
        tg.offEvent?.('themeChanged', syncTheme);
      };
      return true;
    };

    if (!initWebApp()) {
      let attempts = 0;
      pollTimer = setInterval(() => {
        attempts += 1;
        if (initWebApp() || attempts >= 20) {
          if (pollTimer) clearInterval(pollTimer);
        }
      }, 150);
    }

    return () => {
      if (pollTimer) clearInterval(pollTimer);
      cleanup?.();
    };
  }, []);

  useEffect(() => {
    return () => {
      if (cropImageSrc) URL.revokeObjectURL(cropImageSrc);
    };
  }, [cropImageSrc]);

  const haptic = (kind: 'light' | 'success' | 'error') => {
    const hf = window.Telegram?.WebApp?.HapticFeedback;
    if (!hf) return;
    if (kind === 'light') hf.impactOccurred('light');
    else hf.notificationOccurred(kind);
  };

  const openCropForFile = (file: File) => {
    if (cropImageSrc) URL.revokeObjectURL(cropImageSrc);
    const url = URL.createObjectURL(file);
    setOriginalFile(file);
    setCropImageSrc(url);
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      haptic('light');
      openCropForFile(file);
    }
    if (e.target) e.target.value = '';
  };

  // Run OCR ONLY — never sends to AI translation automatically.
  const runOcrOnly = async (fileOrBlob: File | Blob) => {
    setOcrLoading(true);
    setStatusMessage("Reading Ge'ez text (OCR)...");
    const formData = new FormData();
    const filename = fileOrBlob instanceof File ? fileOrBlob.name : 'cropped-geez.png';
    formData.append('file', fileOrBlob, filename);
    formData.append('lang', sourceLang);
    formData.append('auto_clean', 'true');

    try {
      const res = await axios.post(`${API_BASE}/api/ocr-only/`, formData);
      const text = (res.data.text || '').trim();
      setExtractedText(text);
      setOutputText('');
      setStep('review');
      setStatusMessage(
        text
          ? "Check & edit the Ge'ez text below before translating."
          : "No text detected. Try re-cropping closer, or type the Ge'ez text below."
      );
      haptic(text ? 'success' : 'error');
    } catch (err) {
      console.error('OCR failed:', err);
      setStatusMessage("OCR failed. Please try re-cropping or type the text.");
      setStep('review');
      haptic('error');
    } finally {
      setOcrLoading(false);
    }
  };

  const handleCropComplete = async (croppedBlob: Blob) => {
    if (cropImageSrc) URL.revokeObjectURL(cropImageSrc);
    setCropImageSrc(null);
    await runOcrOnly(croppedBlob);
  };

  const handleUseOriginal = async () => {
    if (!originalFile) return;
    if (cropImageSrc) URL.revokeObjectURL(cropImageSrc);
    setCropImageSrc(null);
    await runOcrOnly(originalFile);
  };

  const handleCloseCrop = () => {
    if (cropImageSrc) URL.revokeObjectURL(cropImageSrc);
    setCropImageSrc(null);
  };

  const handleReCrop = () => {
    if (!originalFile) {
      fileInputRef.current?.click();
      return;
    }
    haptic('light');
    openCropForFile(originalFile);
  };

  // Explicit user-triggered AI translation after reviewing/editing the OCR text.
  const handleTranslate = async () => {
    const cleaned = extractedText.trim();
    if (!cleaned || translating) return;

    haptic('light');
    setTranslating(true);
    setStatusMessage("Translating...");
    setOutputText("");
    setActionFeedback("");
    setStep('result');

    try {
      const response = await fetch(`${API_BASE}/api/translate-flexible-stream/`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          text: cleaned,
          source: sourceLang,
          target: targetLang,
        }),
      });

      if (!response.ok || !response.body) {
        throw new Error(`HTTP error ${response.status}`);
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buffer = '';

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed.startsWith('data: ')) continue;
          const raw = trimmed.slice(6);
          if (raw === '[DONE]') break;
          try {
            const data = JSON.parse(raw);
            if (data.chunk) {
              setOutputText((prev) => prev + data.chunk);
            } else if (data.error) {
              setStatusMessage(`Error: ${data.error}`);
            }
          } catch {
            // Ignore malformed SSE frame
          }
        }
      }

      setStatusMessage("Translation ready");
      haptic('success');
    } catch (err) {
      console.error('Stream failed, falling back to batch API:', err);
      try {
        const fallbackRes = await axios.post(`${API_BASE}/api/translate-flexible/`, {
          text: cleaned,
          source: sourceLang,
          target: targetLang,
        });
        setOutputText(fallbackRes.data.translation || "");
        setStatusMessage("Translation ready");
        haptic('success');
      } catch (fallbackErr) {
        console.error('Fallback translation failed:', fallbackErr);
        setStatusMessage("Translation failed. You can edit the text and try again.");
        haptic('error');
      }
    } finally {
      setTranslating(false);
    }
  };

  const swapLanguages = () => {
    const prevSource = sourceLang;
    setSourceLang(targetLang);
    setTargetLang(prevSource);
  };

  const handleCopy = async () => {
    if (!outputText) return;
    await navigator.clipboard.writeText(outputText);
    setCopied(true);
    haptic('success');
    setTimeout(() => setCopied(false), 1800);
  };

  const handleReset = () => {
    setExtractedText('');
    setOutputText('');
    setOriginalFile(null);
    setStatusMessage('');
    setActionFeedback('');
    setStep('input');
  };

  const handleTelegramAction = async (action: 'send' | 'save') => {
    const source = extractedText.trim();
    const translation = outputText.trim();
    if (!source || !translation || submittingAction) return;

    if (initData) {
      setSubmittingAction(action);
      setActionFeedback('');
      haptic('light');
      try {
        const res = await axios.post(`${API_BASE}/api/telegram/mini-app/submit/`, {
          initData,
          source_lang: sourceLang,
          target_lang: targetLang,
          source_text: source,
          translation,
          action,
        });
        if (action === 'save') {
          const docId = res.data?.document_id;
          setActionFeedback(docId ? `Saved to workspace (#${docId})` : 'Saved to workspace');
        } else {
          setActionFeedback('Sent to Telegram chat!');
        }
        haptic('success');
      } catch (err) {
        console.error('Telegram Mini App submit failed:', err);
        setActionFeedback('Could not reach bot backend. Try Copy instead.');
        haptic('error');
      } finally {
        setSubmittingAction(null);
      }
      return;
    }

    if (action === 'send' && window.Telegram?.WebApp?.sendData) {
      window.Telegram.WebApp.sendData(
        JSON.stringify({
          source_lang: sourceLang,
          target_lang: targetLang,
          source_text: source,
          translation,
        })
      );
    }
  };

  const bgPage = isDark ? 'bg-[#0b0d11] text-zinc-100' : 'bg-[#f6f7f9] text-zinc-900';
  const cardBg = isDark ? 'bg-[#141720] border-zinc-800' : 'bg-white border-zinc-200 shadow-sm';
  const mutedText = isDark ? 'text-zinc-400' : 'text-zinc-500';
  const selectCls = isDark
    ? 'bg-zinc-900 border-zinc-700 text-zinc-100'
    : 'bg-white border-zinc-300 text-zinc-800';

  return (
    <div className={`min-h-screen flex flex-col font-sans transition-colors ${bgPage}`}>
      {/* Compact Mini App Header */}
      <header className={`px-4 py-3 border-b flex items-center justify-between ${isDark ? 'border-zinc-800' : 'border-zinc-200 bg-white/80 backdrop-blur'}`}>
        <div className="min-w-0">
          <h1 className="font-black text-lg tracking-tight truncate">አስተርእየ ቃል</h1>
          <p className={`text-[11px] truncate ${mutedText}`}>
            {userName ? `Selam, ${userName} · ` : ''}Crop → Review &amp; Edit → Translate
          </p>
        </div>

        <button
          type="button"
          onClick={() => setIsDark(!isDark)}
          className={`text-xs font-semibold px-2.5 py-1 rounded-full border ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-white text-zinc-700'}`}
        >
          {isDark ? 'Light' : 'Dark'}
        </button>
      </header>

      {/* Stepper Indicator */}
      <div className="px-4 pt-3 pb-1 max-w-lg w-full mx-auto">
        <div className="grid grid-cols-3 gap-1.5 text-[11px] font-semibold text-center">
          <button
            type="button"
            onClick={() => setStep('input')}
            className={`py-1.5 rounded-lg border transition ${step === 'input' ? (isDark ? 'bg-zinc-100 text-zinc-900 border-zinc-100' : 'bg-zinc-900 text-white border-zinc-900') : (isDark ? 'border-zinc-800 text-zinc-400' : 'border-zinc-200 text-zinc-500 bg-white')}`}
          >
            1. Photo / Text
          </button>
          <button
            type="button"
            onClick={() => setStep('review')}
            className={`py-1.5 rounded-lg border transition ${step === 'review' ? (isDark ? 'bg-zinc-100 text-zinc-900 border-zinc-100' : 'bg-zinc-900 text-white border-zinc-900') : (isDark ? 'border-zinc-800 text-zinc-400' : 'border-zinc-200 text-zinc-500 bg-white')}`}
          >
            2. Review &amp; Edit
          </button>
          <button
            type="button"
            onClick={() => outputText && setStep('result')}
            disabled={!outputText && !translating}
            className={`py-1.5 rounded-lg border transition disabled:opacity-40 ${step === 'result' ? (isDark ? 'bg-zinc-100 text-zinc-900 border-zinc-100' : 'bg-zinc-900 text-white border-zinc-900') : (isDark ? 'border-zinc-800 text-zinc-400' : 'border-zinc-200 text-zinc-500 bg-white')}`}
          >
            3. Translation
          </button>
        </div>
      </div>

      <main className="flex-1 px-4 py-3 max-w-lg w-full mx-auto flex flex-col gap-3">
        {/* Language Bar */}
        <div className="flex items-center gap-2">
          <select
            value={sourceLang}
            onChange={(e) => setSourceLang(e.target.value)}
            className={`flex-1 min-w-0 border rounded-xl px-3 py-2 text-xs font-semibold outline-none ${selectCls}`}
          >
            <option value="Ge'ez">Ge&apos;ez (ግዕዝ)</option>
            <option value="Amharic">Amharic (አማርኛ)</option>
            <option value="English">English</option>
          </select>

          <button
            type="button"
            onClick={swapLanguages}
            title="Swap languages"
            className={`p-2 rounded-xl border ${selectCls}`}
          >
            <SwapIcon />
          </button>

          <select
            value={targetLang}
            onChange={(e) => setTargetLang(e.target.value)}
            className={`flex-1 min-w-0 border rounded-xl px-3 py-2 text-xs font-semibold outline-none ${selectCls}`}
          >
            <option value="Amharic">Amharic (አማርኛ)</option>
            <option value="English">English</option>
            <option value="Ge'ez">Ge&apos;ez (ግዕዝ)</option>
          </select>
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept="image/*"
          onChange={handleFileChange}
          className="hidden"
        />

        {/* STEP 1: Upload / Capture Photo or Type */}
        {step === 'input' && (
          <div className={`rounded-2xl border p-5 flex flex-col gap-4 ${cardBg}`}>
            <div>
              <h2 className="text-sm font-bold">Scan &amp; Crop Ge&apos;ez Text</h2>
              <p className={`text-xs mt-1 leading-relaxed ${mutedText}`}>
                Take or choose a photo of a manuscript line. You&apos;ll crop it first, then review and edit the read text before any AI translation runs.
              </p>
            </div>

            <button
              type="button"
              disabled={ocrLoading}
              onClick={() => fileInputRef.current?.click()}
              className={`w-full py-4 px-4 rounded-xl font-bold text-sm flex items-center justify-center gap-2 transition active:scale-[0.99] ${isDark ? 'bg-zinc-100 text-zinc-900 hover:bg-white' : 'bg-zinc-900 text-white hover:bg-black'}`}
            >
              {ocrLoading ? <SpinnerIcon /> : <CameraIcon />}
              <span>{ocrLoading ? 'Reading OCR...' : 'Take or Choose Photo'}</span>
            </button>

            <div className="relative flex items-center py-1">
              <div className={`flex-grow border-t ${isDark ? 'border-zinc-800' : 'border-zinc-200'}`} />
              <span className={`px-3 text-[11px] uppercase tracking-wider ${mutedText}`}>or</span>
              <div className={`flex-grow border-t ${isDark ? 'border-zinc-800' : 'border-zinc-200'}`} />
            </div>

            <button
              type="button"
              onClick={() => {
                setStatusMessage("Type or paste Ge'ez text, then tap Translate.");
                setStep('review');
              }}
              className={`w-full py-3 px-4 rounded-xl border text-xs font-semibold flex items-center justify-center gap-2 transition ${isDark ? 'border-zinc-700 bg-zinc-900 text-zinc-200 hover:bg-zinc-800' : 'border-zinc-300 bg-zinc-50 text-zinc-800 hover:bg-zinc-100'}`}
            >
              <EditIcon />
              <span>Type or Paste Ge&apos;ez Text</span>
            </button>
          </div>
        )}

        {/* STEP 2: Review & Edit Extracted Ge'ez Text (NO AI call yet!) */}
        {step === 'review' && (
          <div className={`rounded-2xl border p-4 flex-1 flex flex-col gap-3 ${cardBg}`}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <EditIcon className="w-3.5 h-3.5 text-amber-500" />
                <span className="text-xs font-bold uppercase tracking-wider">
                  Review &amp; Edit {sourceLang}
                </span>
              </div>

              <div className="flex items-center gap-1.5">
                {originalFile && (
                  <button
                    type="button"
                    onClick={handleReCrop}
                    disabled={ocrLoading}
                    className={`text-[11px] font-semibold px-2.5 py-1 rounded-lg border flex items-center gap-1 ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-zinc-50 text-zinc-700'}`}
                  >
                    <CropIcon className="w-3 h-3" />
                    <span>Re-crop</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => fileInputRef.current?.click()}
                  disabled={ocrLoading}
                  className={`text-[11px] font-semibold px-2.5 py-1 rounded-lg border ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-zinc-50 text-zinc-700'}`}
                >
                  New Photo
                </button>
              </div>
            </div>

            {statusMessage && (
              <p className={`text-xs px-3 py-2 rounded-lg border ${isDark ? 'bg-amber-950/30 border-amber-800/50 text-amber-200' : 'bg-amber-50 border-amber-200 text-amber-900'}`}>
                {ocrLoading ? 'Reading OCR...' : statusMessage}
              </p>
            )}

            <textarea
              value={extractedText}
              onChange={(e) => setExtractedText(e.target.value)}
              rows={8}
              placeholder="Extracted Ge'ez text will appear here. Check and fix any characters before translating..."
              className={`flex-1 w-full rounded-xl border p-3 text-base font-serif leading-relaxed outline-none resize-y ${isDark ? 'bg-[#0b0d11] border-zinc-800 text-zinc-100 placeholder:text-zinc-600 focus:border-zinc-600' : 'bg-[#fafafa] border-zinc-200 text-zinc-900 placeholder:text-zinc-400 focus:border-zinc-400'}`}
            />

            <div className="flex items-center justify-between gap-2 pt-1">
              <span className={`text-[11px] ${mutedText}`}>
                {extractedText.trim().length} chars · AI not called yet
              </span>

              <button
                type="button"
                onClick={handleTranslate}
                disabled={ocrLoading || translating || !extractedText.trim()}
                className={`px-5 py-2.5 rounded-full text-xs font-bold uppercase tracking-wider flex items-center gap-2 transition disabled:opacity-40 ${isDark ? 'bg-zinc-100 text-zinc-900 hover:bg-white' : 'bg-zinc-900 text-white hover:bg-black'}`}
              >
                {translating && <SpinnerIcon className="w-3.5 h-3.5" />}
                <span>{translating ? 'Translating...' : `Translate to ${targetLang}`}</span>
              </button>
            </div>
          </div>
        )}

        {/* STEP 3: Translation Output */}
        {step === 'result' && (
          <div className={`rounded-2xl border p-4 flex-1 flex flex-col gap-3 ${cardBg}`}>
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-bold uppercase tracking-wider">
                {targetLang} Translation
              </span>
              <button
                type="button"
                onClick={() => setStep('review')}
                className={`text-[11px] font-semibold px-2.5 py-1 rounded-lg border flex items-center gap-1 ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-zinc-50 text-zinc-700'}`}
              >
                <EditIcon className="w-3 h-3" />
                <span>Edit {sourceLang}</span>
              </button>
            </div>

            <div className={`rounded-xl border p-3 text-xs font-serif whitespace-pre-wrap ${isDark ? 'bg-[#0b0d11]/60 border-zinc-800 text-zinc-400' : 'bg-zinc-50 border-zinc-200 text-zinc-600'}`}>
              {extractedText}
            </div>

            <div className={`flex-1 rounded-xl border p-3.5 text-base font-serif leading-relaxed whitespace-pre-wrap min-h-[160px] ${isDark ? 'bg-[#0b0d11] border-zinc-800 text-zinc-100' : 'bg-white border-zinc-200 text-zinc-900'}`}>
              {outputText || (translating ? 'Translating...' : 'No output')}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <button
                type="button"
                onClick={handleReset}
                className={`text-xs font-semibold px-3.5 py-2 rounded-xl border ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-zinc-50 text-zinc-700'}`}
              >
                New Scan
              </button>

              <div className="flex flex-wrap items-center gap-2">
                {inTelegram && (initData || window.Telegram?.WebApp?.sendData) && outputText && (
                  <button
                    type="button"
                    disabled={submittingAction !== null}
                    onClick={() => handleTelegramAction('send')}
                    className={`text-xs font-semibold px-3 py-2 rounded-xl border disabled:opacity-50 ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-white text-zinc-800'}`}
                  >
                    {submittingAction === 'send' ? 'Sending...' : 'Send to Chat'}
                  </button>
                )}

                {inTelegram && initData && outputText && (
                  <button
                    type="button"
                    disabled={submittingAction !== null}
                    onClick={() => handleTelegramAction('save')}
                    className={`text-xs font-semibold px-3 py-2 rounded-xl border disabled:opacity-50 ${isDark ? 'border-zinc-700 bg-zinc-800 text-zinc-200' : 'border-zinc-300 bg-white text-zinc-800'}`}
                  >
                    {submittingAction === 'save' ? 'Saving...' : 'Save'}
                  </button>
                )}

                <button
                  type="button"
                  onClick={handleCopy}
                  disabled={!outputText}
                  className={`text-xs font-bold px-4 py-2 rounded-full transition disabled:opacity-40 ${isDark ? 'bg-zinc-100 text-zinc-900' : 'bg-zinc-900 text-white'}`}
                >
                  {copied ? 'Copied!' : 'Copy'}
                </button>
              </div>
            </div>

            {actionFeedback && (
              <p className={`text-xs text-right ${mutedText}`}>{actionFeedback}</p>
            )}
          </div>
        )}
      </main>

      {/* Crop Modal */}
      {cropImageSrc && (
        <ImageCropModal
          imageSrc={cropImageSrc}
          isDark={isDark}
          onCropComplete={handleCropComplete}
          onUseOriginal={handleUseOriginal}
          onClose={handleCloseCrop}
        />
      )}
    </div>
  );
}
