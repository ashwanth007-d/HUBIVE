export default function Logo({ size = 36, showText = true, caption, className = '' }) {
  return (
    <div className={`flex items-center gap-3 ${className}`}>
      <img
        src="/apple-touch-icon.jpeg"
        alt="Hubive"
        width={size}
        height={size}
        className="rounded-xl"
        style={{ width: size, height: size }}
      />
      {showText && (
        <div>
          <img
            src="/hubive-wordmark-crop.png"
            alt="Hubive — Automated Video Engine"
            style={{ height: size * 1.15 }}
          />
          {caption && (
            <p className="text-[9px] text-gray-400 font-bold tracking-[0.2em] uppercase leading-none mt-0.5">
              {caption}
            </p>
          )}
        </div>
      )}
    </div>
  )
}
