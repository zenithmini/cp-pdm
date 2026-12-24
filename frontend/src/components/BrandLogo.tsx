// P102：公司商標。檔案放在 public/brand，不連外部網址，內網也能顯示。
// tone 指底色：dark＝放在深色底（白字版），light＝放在淺色底（黑字版）。

const RATIO = { full: 330.476 / 86.792, mark: 116 / 86.792 };

export default function BrandLogo({ variant = "full", tone = "dark", height = 32 }: { variant?: "full" | "mark"; tone?: "dark" | "light"; height?: number }) {
  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      src={`/brand/${variant === "full" ? "logo" : "mark"}-${tone}.svg`}
      alt="CAMPOWER 康普"
      width={Math.round(height * RATIO[variant])}
      height={height}
      style={{ display: "block", flex: "none" }}
      data-testid="brand-logo"
    />
  );
}
