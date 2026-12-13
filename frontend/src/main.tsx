import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";
import { ToastProvider } from "./components/Feedback";
import "./styles.css";
import { applyBranding, savedLook } from "./branding";
import { installKeyboardAvoidance } from "./keyboard";

// The company's colour from the last visit, before anything draws (no flash
// of Relay's own colours on a reload); the portal checks it again at once.
const look = savedLook();
applyBranding(look?.color ?? null, { accent: look?.accent, text: look?.text });

// Inside the Relay Operator phone app: app-like chrome (no browser assumptions).
if (navigator.userAgent.includes("RelayOperator")) document.documentElement.classList.add("in-app");

// Phones: the field being typed in is never covered by the tab bar or the keyboard.
installKeyboardAvoidance();

createRoot(document.getElementById("root")!).render(<StrictMode><ThemeProvider><I18nProvider><ToastProvider><App /></ToastProvider></I18nProvider></ThemeProvider></StrictMode>);
