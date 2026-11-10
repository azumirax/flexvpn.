// The Signal dot mark: a 3×3 dot grid with one signal-red dot. Decorative; the brand name
// beside it is the brand (DESIGN.md). Presentation only.
export function BrandMark({ size = 24 }: { size?: number }) {
  const faint = new Set([4, 5]);
  return (
    <svg className="dotmark" width={size} height={size} viewBox="0 0 30 30" aria-hidden="true" focusable="false">
      {Array.from({ length: 9 }, (_, i) => (
        <circle key={i} className={i === 2 ? "signal" : faint.has(i) ? "off" : undefined} cx={(i % 3) * 10 + 5} cy={Math.floor(i / 3) * 10 + 5} r={3.6} />
      ))}
    </svg>
  );
}
