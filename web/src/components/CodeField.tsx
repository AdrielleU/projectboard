/** Phones offer the code from the authenticator app because of autoComplete. */
export function CodeField({ label, autoFocus }: { label: string; autoFocus?: boolean }) {
  return (
    <label className="flex flex-col gap-1">
      {label}
      <input
        className="field font-mono tracking-widest"
        name="code"
        autoComplete="one-time-code"
        autoCapitalize="none"
        spellCheck={false}
        maxLength={30}
        autoFocus={autoFocus}
        required
      />
    </label>
  )
}
