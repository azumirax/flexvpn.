// Signal design primitives for the payment page (DESIGN.md): line icons, 7×7 dot-matrix
// glyphs and the brand mark. Decorative only; every glyph is aria-hidden next to real text.

const PATHS = {
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V6a2 2 0 0 1 2-2h8" />
    </>
  ),
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  chev: <path d="M14.5 6 8.5 12l6 6" />,
  refresh: (
    <>
      <path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3" />
      <path d="M19.5 4.5v4h-4" />
    </>
  ),
  chat: (
    <>
      <path d="M4.5 5.5h15v10.5H10l-5.5 4z" />
      <path d="M8.5 10h7" />
    </>
  ),
  bank: (
    <>
      <path d="M3.5 9 12 4.5 20.5 9" />
      <path d="M5.5 9.5v8M9.8 9.5v8M14.2 9.5v8M18.5 9.5v8M3.5 20h17" />
    </>
  ),
  upload: (
    <>
      <path d="M12 15.5V4.5M7.5 9 12 4.5 16.5 9" />
      <path d="M4.5 15v4.5h15V15" />
    </>
  ),
  back: <path d="M9.5 6l6 6-6 6" />,
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, className = "" }: { name: IconName; className?: string }) {
  return (
    <svg className={`icon ${className}`} viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

// Off dots are drawn faintly so the matrix reads as a matrix.
const GLYPHS = {
  check: ["0000000", "0000001", "0000010", "1000100", "0101000", "0010000", "0000000"],
  cross: ["1000001", "0100010", "0010100", "0001000", "0010100", "0100010", "1000001"],
  hourglass: ["1111111", "0100010", "0010100", "0001000", "0010100", "0111110", "1111111"],
  clock: ["0011100", "0100010", "1001001", "1001101", "1000001", "0100010", "0011100"],
  bang: ["0001000", "0001000", "0001000", "0001000", "0000000", "0001000", "0000000"],
} as const;

export type GlyphName = keyof typeof GLYPHS;

export function Glyph({ name, className = "" }: { name: GlyphName; className?: string }) {
  const rows = GLYPHS[name];
  const step = 10;
  return (
    <svg
      className={`glyph ${className}`}
      viewBox={`0 0 ${rows[0].length * step} ${rows.length * step}`}
      aria-hidden="true"
      focusable="false"
    >
      {rows.flatMap((row, y) =>
        [...row].map((cell, x) => (
          <circle
            key={`${x}-${y}`}
            className={cell === "1" ? undefined : "off"}
            cx={x * step + 5}
            cy={y * step + 5}
            r={3.6}
          />
        )),
      )}
    </svg>
  );
}

/** 3×3 dot mark; one signal-red dot. Not a logo: the brand name beside it is the brand. */
export function BrandMark() {
  const off = new Set([4, 5]);
  return (
    <svg className="glyph mark" width="22" height="22" viewBox="0 0 30 30" aria-hidden="true" focusable="false">
      {Array.from({ length: 9 }, (_, i) => (
        <circle
          key={i}
          className={i === 2 ? "signal" : off.has(i) ? "off" : undefined}
          cx={(i % 3) * 10 + 5}
          cy={Math.floor(i / 3) * 10 + 5}
          r={3.6}
        />
      ))}
    </svg>
  );
}

/** A row of dots; the first `on` are filled (from the start edge, i.e. the right in RTL). */
export function DotRow({ total, on, className }: { total: number; on: number; className: string }) {
  return (
    <span className={className} aria-hidden="true">
      {Array.from({ length: total }, (_, i) => (
        <i key={i} className={i < on ? "on" : undefined} />
      ))}
    </span>
  );
}
