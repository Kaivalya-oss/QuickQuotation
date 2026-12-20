import { useEffect, useState } from "react";
import { useLocation } from "react-router-dom";

/** On narrow screens the side menu folds into a top bar with a Menu button (see .mobile-bar in styles.css).
 * It closes again whenever the page changes. On wider screens none of this shows. */
export function useMobileMenu() {
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  useEffect(() => setOpen(false), [pathname]);
  return { open, toggle: () => setOpen((o) => !o), className: open ? "sidebar open" : "sidebar" };
}

export function MenuButton({ open, toggle, alert = 0 }: { open: boolean; toggle: () => void; alert?: number }) {
  return (
    <button className="menu-button" aria-expanded={open} aria-controls="side-menu" onClick={toggle}>
      {open ? "✕ Close" : "☰ Menu"}{!open && alert > 0 && <span className="badge">{alert}</span>}
    </button>
  );
}
