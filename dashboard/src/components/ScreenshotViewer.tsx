import { useState, useEffect, useRef } from 'react'
import { Dialog, DialogContent } from '@/components/ui/dialog'

export interface ScreenshotViewerProps {
  src: string
  onClose: () => void
}

/**
 * Full-size screenshot viewer with:
 * - Ctrl+Scroll zoom (non-passive native listener so e.preventDefault works)
 * - Regular scroll to pan when zoomed in
 * - +/−/Reset toolbar buttons
 * - maxWidth:none so images can grow beyond the container at >100% zoom
 */
export function ScreenshotViewer({ src, onClose }: ScreenshotViewerProps) {
  const [zoom, setZoom] = useState(1)
  const containerRef = useRef<HTMLDivElement>(null)

  // Native (non-passive) wheel listener so e.preventDefault() actually blocks
  // the browser's own Ctrl+Scroll zoom.
  useEffect(() => {
    const el = containerRef.current
    if (!el) return
    const handler = (e: WheelEvent) => {
      if (e.ctrlKey) {
        e.preventDefault()
        setZoom((z) => Math.min(5, Math.max(0.25, z + (e.deltaY > 0 ? -0.15 : 0.15))))
      }
    }
    el.addEventListener('wheel', handler, { passive: false })
    return () => el.removeEventListener('wheel', handler)
  }, [])

  return (
    <Dialog open onOpenChange={onClose}>
      <DialogContent className="max-w-[95vw] w-[95vw] p-0 gap-0">
        {/* Toolbar */}
        <div className="flex items-center justify-between px-3 py-1.5 border-b bg-muted/40 text-xs text-muted-foreground select-none">
          <span>Ctrl+Scroll to zoom · scroll to pan</span>
          <div className="flex items-center gap-1">
            <button
              role="button"
              aria-label="−"
              className="px-2 py-0.5 rounded hover:bg-muted"
              onClick={() => setZoom((z) => Math.max(0.25, parseFloat((z - 0.25).toFixed(2))))}
            >
              −
            </button>
            <span className="w-14 text-center tabular-nums">{Math.round(zoom * 100)}%</span>
            <button
              role="button"
              aria-label="+"
              className="px-2 py-0.5 rounded hover:bg-muted"
              onClick={() => setZoom((z) => Math.min(5, parseFloat((z + 0.25).toFixed(2))))}
            >
              +
            </button>
            <button
              role="button"
              aria-label="Reset"
              className="px-2 py-0.5 rounded hover:bg-muted ml-1"
              onClick={() => setZoom(1)}
            >
              Reset
            </button>
          </div>
        </div>
        {/* Scrollable image area */}
        <div
          ref={containerRef}
          style={{ maxHeight: '85vh', overflow: 'auto' }}
        >
          <img
            src={src}
            alt="Screenshot"
            style={{
              width: `${zoom * 100}%`,
              maxWidth: 'none',  // override Tailwind's img reset so zoom > 100% works
              display: 'block',
            }}
            draggable={false}
          />
        </div>
      </DialogContent>
    </Dialog>
  )
}
