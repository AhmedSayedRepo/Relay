import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { I18nProvider } from "./i18n";
import { ThemeProvider } from "./preferences";
import { ToastProvider } from "./components/Feedback";
import "./styles.css";
import { applySwitches } from "./diagnostics";

// Inside the Relay Operator phone app: app-like chrome (no browser assumptions).
if (navigator.userAgent.includes("RelayOperator")) document.documentElement.classList.add("in-app");

applySwitches();

createRoot(document.getElementById("root")!).render(<StrictMode><ThemeProvider><I18nProvider><ToastProvider><App /></ToastProvider></I18nProvider></ThemeProvider></StrictMode>);
