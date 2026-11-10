"use client";

// 7×7 dot glyphs (DESIGN.md: dots are the recurring form). Each row is a 7-bit string.
const DOTS: Record<string, string[]> = {
  check: ["0000000", "0000001", "0000010", "1000100", "0101000", "0010000", "0000000"],
  alert: ["0001000", "0001000", "0001000", "0001000", "0000000", "0001000", "0000000"],
  dot: ["0000000", "0000000", "0011100", "0011100", "0011100", "0000000", "0000000"],
  wait: ["0000000", "0000000", "0000000", "1010101", "0000000", "0000000", "0000000"],
  ring: ["0011100", "0100010", "1000001", "1000001", "1000001", "0100010", "0011100"],
};

export function DotGlyph({ name, size = 14, className }: { name: keyof typeof DOTS; size?: number; className?: string }) {
  const rows = DOTS[name];
  return (
    <svg className={`dotglyph${className ? ` ${className}` : ""}`} width={size} height={size} viewBox="0 0 14 14" aria-hidden="true">
      {rows.flatMap((row, y) =>
        [...row].map((bit, x) => (
          <circle key={`${x}-${y}`} cx={x * 2 + 1} cy={y * 2 + 1} r={0.78} className={bit === "1" ? "on" : "off"} />
        )),
      )}
    </svg>
  );
}
