/**
 * Failing tests for ScreenshotViewer BEFORE it is fixed.
 *
 * Run:  npm test -- ScreenshotViewer
 *
 * These tests document the bugs:
 *   1. +/− buttons: width doesn't change because Tailwind's img reset applies
 *      max-width:100%, capping the zoom even though state updates.
 *      Fix: add maxWidth:'none' to the img.
 *
 *   2. Ctrl+Scroll: React's onWheel is passive → e.preventDefault() is a no-op.
 *      Fix: attach a native { passive:false } listener via useRef + useEffect.
 */
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { ScreenshotViewer } from '../components/ScreenshotViewer'

describe('ScreenshotViewer', () => {
  it('renders at 100% zoom by default', () => {
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={vi.fn()} />)
    expect(screen.getByRole('img')).toHaveStyle({ width: '100%' })
    expect(screen.getByText('100%')).toBeInTheDocument()
  })

  it('increases zoom when + is clicked', async () => {
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: '+' }))
    // 1 + 0.25 = 1.25 → 125%
    expect(screen.getByText('125%')).toBeInTheDocument()
    expect(screen.getByRole('img')).toHaveStyle({ width: '125%' })
  })

  it('decreases zoom when − is clicked', async () => {
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: '−' }))
    expect(screen.getByText('75%')).toBeInTheDocument()
    expect(screen.getByRole('img')).toHaveStyle({ width: '75%' })
  })

  it('resets zoom to 100% when Reset is clicked', async () => {
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={vi.fn()} />)
    await userEvent.click(screen.getByRole('button', { name: '+' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.getByText('100%')).toBeInTheDocument()
    expect(screen.getByRole('img')).toHaveStyle({ width: '100%' })
  })

  it('image has maxWidth:none so it can grow beyond the container', () => {
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={vi.fn()} />)
    // maxWidth:none is the fix for Tailwind's img reset capping the zoom
    expect(screen.getByRole('img')).toHaveStyle({ maxWidth: 'none' })
  })

  it('calls onClose when dialog is closed', async () => {
    const onClose = vi.fn()
    render(<ScreenshotViewer src="https://test.com/img.png" onClose={onClose} />)
    await userEvent.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalled()
  })
})
