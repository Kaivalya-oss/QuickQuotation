import { useEffect, useState } from "react";

// Every user can pick Light, Dark or System (follow the device). The choice is a per-device convenience kept in
// localStorage; if storage isn't available the app simply follows the system setting.
export type ThemeChoice = "system" | "light" | "dark";
const KEY = "qq.theme";

function read(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

export function applyTheme(choice: ThemeChoice) {
  const root = document.documentElement;
  if (choice === "system") root.removeAttribute("data-theme");
  else root.setAttribute("data-theme", choice);
}

/** Call once before the first render so the page never flashes the wrong theme. */
export function initTheme() {
  applyTheme(read());
}

export function ThemeSwitch({ compact = false }: { compact?: boolean }) {
  const [choice, setChoice] = useState<ThemeChoice>(read);
  useEffect(() => {
    applyTheme(choice);
    try {
      if (choice === "system") localStorage.removeItem(KEY);
      else localStorage.setItem(KEY, choice);
    } catch {
      /* not saved; still applied for this visit */
    }
  }, [choice]);

  return (
    <div className={`theme-switch${compact ? " compact" : ""}`} role="radiogroup" aria-label="Theme">
      {(["system", "light", "dark"] as ThemeChoice[]).map((c) => (
        <button key={c} type="button" role="radio" aria-checked={choice === c}
          className={choice === c ? "on" : ""} onClick={() => setChoice(c)}>
          {c === "system" ? "System" : c === "light" ? "Light" : "Dark"}
        </button>
      ))}
    </div>
  );
}
