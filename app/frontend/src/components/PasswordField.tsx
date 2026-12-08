import { useState } from "react";
import { Icon } from "./Icon";

/**
 * A password input with a button that shows what was typed, so one field is
 * enough where a form would otherwise ask twice. `go`: a round submit arrow
 * inside the field (the sign-in), enabled with `canGo`.
 */
export function PasswordField({
  id, value, onChange, autoComplete, placeholder, autoFocus, minLength, label, round, go, canGo = true, required = true,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  /** "off" for another service's password, which the browser should not fill in with Calavera's. */
  autoComplete: "current-password" | "new-password" | "off";
  placeholder?: string;
  autoFocus?: boolean;
  minLength?: number;
  /** The accessible name when there is no visible <label>. */
  label?: string;
  round?: boolean;
  go?: string;
  canGo?: boolean;
  required?: boolean;
}) {
  const [shown, setShown] = useState(false);
  return (
    <div className={`field-pw${go ? " has-go" : ""}${round ? " round" : ""}`}>
      <input
        id={id}
        className="field-input"
        type={shown ? "text" : "password"}
        autoComplete={autoComplete}
        autoCapitalize="off"
        autoCorrect="off"
        spellCheck={false}
        placeholder={placeholder}
        aria-label={label}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        autoFocus={autoFocus}
        minLength={minLength}
        required={required}
      />
      <button
        type="button"
        className="field-eye"
        onClick={() => setShown(!shown)}
        aria-label={shown ? "Hide password" : "Show password"}
        aria-pressed={shown}
        aria-controls={id}
      >
        <Icon name={shown ? "eyeOff" : "eye"} size={18} />
      </button>
      {go && (
        <button type="submit" className="field-go" aria-label={go} disabled={!canGo}>
          <Icon name="arrow" size={18} weight={2.4} />
        </button>
      )}
    </div>
  );
}
