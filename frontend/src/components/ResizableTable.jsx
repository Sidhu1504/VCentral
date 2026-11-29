import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Table } from 'antd'
import { useLocation } from 'react-router-dom'
import './resizable.css'

const MIN = 50

function colKey(c, i) {
  if (c.key !== undefined) return String(c.key)
  if (Array.isArray(c.dataIndex)) return c.dataIndex.join('.')
  return c.dataIndex !== undefined ? String(c.dataIndex) : `#${i}`
}

function load(key) {
  try {
    return JSON.parse(localStorage.getItem(key) || '{}') || {}
  } catch {
    return {}
  }
}

/** Header cell with a drag handle on its right edge (double-click the handle to reset the table's widths). */
function ResizableTitle({ onResizeStart, onResizeReset, children, onClick, ...rest }) {
  const ref = useRef(null)
  const dragged = useRef(false)
  if (!onResizeStart) return <th {...rest} onClick={onClick}>{children}</th>
  const down = (e) => {
    if (e.button !== 0) return
    e.preventDefault()
    e.stopPropagation()
    dragged.current = false
    onResizeStart(ref.current, e.clientX, () => { dragged.current = true })
  }
  return (
    <th ref={ref} {...rest}
      onClick={(e) => {
        // A drag that ends over the header must not also sort the column.
        if (dragged.current) {
          dragged.current = false
          return
        }
        onClick?.(e)
      }}>
      {children}
      <span className="col-resize-handle" onMouseDown={down} onClick={(e) => e.stopPropagation()}
        onDoubleClick={(e) => { e.stopPropagation(); onResizeReset() }}
        title="Drag to resize the column. Double-click to reset all columns." />
    </th>
  )
}

/**
 * antd Table whose columns can be resized by dragging the header edge, like a spreadsheet. Widths are kept per
 * page and table (in this browser only). Drop-in replacement: import Table from '../components/ResizableTable'.
 */
export default function ResizableTable({ columns, components, tableLayout, ...props }) {
  const { pathname } = useLocation()
  const keys = (columns || []).map(colKey)
  const storageKey = `vcentral.cols:${pathname.replace(/\/\d+(?=\/|$)/g, '/:id')}:${keys.join('|')}`
  const [widths, setWidths] = useState(() => load(storageKey))
  useEffect(() => setWidths(load(storageKey)), [storageKey])
  useEffect(() => {
    try {
      if (Object.keys(widths).length) localStorage.setItem(storageKey, JSON.stringify(widths))
      else localStorage.removeItem(storageKey)
    } catch { /* storage unavailable: widths last for this visit */ }
  }, [widths, storageKey])

  const start = useCallback((th, x0, markDragged) => {
    const row = th.parentElement
    // Freeze every column at its current width first, so dragging one does not reflow the others.
    const current = {}
    for (const cell of row.children) {
      if (cell.dataset.colkey) current[cell.dataset.colkey] = cell.offsetWidth
    }
    const key = th.dataset.colkey
    const w0 = th.offsetWidth
    setWidths((prev) => ({ ...current, ...prev }))
    document.body.classList.add('col-resizing')
    const move = (e) => {
      if (Math.abs(e.clientX - x0) > 2) markDragged()
      setWidths((prev) => ({ ...prev, [key]: Math.max(MIN, Math.round(w0 + e.clientX - x0)) }))
    }
    const up = () => {
      document.removeEventListener('mousemove', move)
      document.removeEventListener('mouseup', up)
      document.body.classList.remove('col-resizing')
    }
    document.addEventListener('mousemove', move)
    document.addEventListener('mouseup', up)
  }, [])
  const reset = useCallback(() => setWidths({}), [])

  const resized = Object.keys(widths).length > 0
  const cols = useMemo(() => (columns || []).map((c, i) => {
    const k = keys[i]
    const width = widths[k] ?? c.width
    return {
      ...c,
      width,
      ellipsis: resized ? (c.ellipsis ?? true) : c.ellipsis,
      onHeaderCell: (col) => ({
        ...(c.onHeaderCell?.(col) || {}),
        'data-colkey': k,
        onResizeStart: start,
        onResizeReset: reset,
      }),
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [columns, widths, resized, start, reset])

  const merged = useMemo(() => ({
    ...(components || {}),
    header: { ...(components?.header || {}), cell: ResizableTitle },
  }), [components])

  return <Table {...props} columns={cols} components={merged} tableLayout={resized ? 'fixed' : tableLayout} />
}

ResizableTable.Summary = Table.Summary
ResizableTable.SELECTION_ALL = Table.SELECTION_ALL
ResizableTable.SELECTION_INVERT = Table.SELECTION_INVERT
ResizableTable.SELECTION_NONE = Table.SELECTION_NONE
ResizableTable.EXPAND_COLUMN = Table.EXPAND_COLUMN
ResizableTable.SELECTION_COLUMN = Table.SELECTION_COLUMN
