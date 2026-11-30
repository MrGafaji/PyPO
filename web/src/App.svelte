<script lang="ts">
  import { onMount } from 'svelte'
  import VectorField from './lib/VectorField.svelte'

  type QuadricType = 'Parabola' | 'Hyperbola' | 'Ellipse'
  type AddElementKind = 'plane' | 'quadric' | 'tube' | 'gaussian'
  type ParameterMode = 'focus' | 'manual' | ''
  type GridMode = 'xy' | 'uv' | 'AoE' | ''
  type ElementCategory = 'reflector' | 'frame'
  type ElementSummary = {
    name: string
    type: string
    category: ElementCategory
    raytrace_target?: boolean
  }
  type TransformTarget = { name: string; category: ElementCategory }
  type TransformOperation = 'translation' | 'rotation'
  type TransformMode = 'relative' | 'absolute'
  type PlotTarget =
    | { kind: 'element'; name: string }
    | { kind: 'frame'; name: string }
    | { kind: 'system' }

  const vectorFields = new Set([
    'focus_1',
    'focus_2',
    'vertex',
    'coeffs',
    'gridsize',
    'lims_x',
    'lims_y',
    'lims_u',
    'lims_v',
    'lims_Az',
    'lims_El',
    'gcenter',
  ])
  const scalarFields = new Set([
    'ecc',
    'ecc_uv',
    'rot_uv',
    'rms',
    'rms_seed',
    'nRays',
    'nRing',
    'angx0',
    'angy0',
    'x0',
    'y0',
    'n',
    'lam',
    'seed',
  ])
  const integerFields = new Set(['gridsize', 'rms_seed', 'nRays', 'nRing', 'seed'])
  const formTitles: Record<AddElementKind, string> = {
    plane: 'Plane reflector',
    quadric: 'Quadric surface',
    tube: 'Tube raytrace frame',
    gaussian: 'Gaussian raytrace frame',
  }
  const maxPlotSize = 1600
  const minPlotSize = 100
  const webaggHorizontalGutter = 40
  const webaggVerticalGutter = 90
  const workspacePadding = 48

  function isElementSummaryArray(value: unknown): value is ElementSummary[] {
    return (
      Array.isArray(value) &&
      value.every(
        (element) =>
          typeof element === 'object' &&
          element !== null &&
          'name' in element &&
          typeof element.name === 'string' &&
          'type' in element &&
          typeof element.type === 'string' &&
          'category' in element &&
          (element.category === 'reflector' || element.category === 'frame'),
      )
    )
  }

  function isStringArray(value: unknown): value is string[] {
    return Array.isArray(value) && value.every((item: unknown) => typeof item === 'string')
  }

  async function postJson(endpoint: string, payload: unknown): Promise<unknown> {
    const response = await fetch(endpoint, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
    const data: unknown = await response.json()
    if (!response.ok) {
      const message =
        typeof data === 'object' &&
        data !== null &&
        'error' in data &&
        typeof data.error === 'string'
          ? data.error
          : `PyPO server returned HTTP ${response.status}`
      throw new Error(message)
    }
    return data
  }

  let reflectorsOpen = $state(true)
  let framesOpen = $state(true)
  let formOpen = $state(false)
  let rayTraceOpen = $state(false)
  let elements = $state<ElementSummary[]>([])
  let elementKind = $state<AddElementKind | ''>('')
  let quadricType = $state<QuadricType | ''>('')
  let parameterMode = $state<ParameterMode>('')
  let gridMode = $state<GridMode>('')
  let elementName = $state('')
  let orientation = $state('')
  let surfaceError = $state(false)
  let seedMode = $state<'random' | 'fixed'>('random')
  let plotStatus = $state('')
  let plotError = $state(false)
  let plotUrl = $state('')
  let plotTarget = $state<PlotTarget | null>(null)
  let addError = $state('')
  let addingElement = $state(false)
  let removalError = $state('')
  let removingElement = $state<string | null>(null)
  let currentSystemName = $state('')
  let savedSystems = $state<string[]>([])
  let unsavedChanges = $state(false)
  let systemDialog = $state<'save' | 'load' | ''>('')
  let systemNameInput = $state('')
  let selectedSystemName = $state('')
  let systemActionError = $state('')
  let systemActionBusy = $state(false)
  let transformTarget = $state<TransformTarget | null>(null)
  let transformOperation = $state<TransformOperation>('translation')
  let transformMode = $state<TransformMode>('relative')
  let transformError = $state('')
  let transforming = $state(false)
  let rayTraceError = $state('')
  let rayTracing = $state(false)
  let formElement = $state<HTMLFormElement>()
  let transformFormElement = $state<HTMLFormElement>()
  let rayTraceFormElement = $state<HTMLFormElement>()
  let workspaceCanvas = $state<HTMLElement>()
  const reflectorElements = $derived(elements.filter((element) => element.category === 'reflector'))
  const frameElements = $derived(elements.filter((element) => element.category === 'frame'))
  const rayTraceTargets = $derived(
    reflectorElements.filter((element) => element.raytrace_target !== false),
  )
  const formTitle = $derived(elementKind ? formTitles[elementKind] : 'Add element')
  let plotResizeTimer: number | undefined
  let plotRequestId = 0

  onMount(() => {
    void loadElements()
    void refreshSavedSystems()

    const closeMenusOnOutsideClick = (event: MouseEvent) => {
      const target = event.target
      if (!(target instanceof Node)) {
        return
      }
      document
        .querySelectorAll<HTMLDetailsElement>('.add-menu[open], .element-menu[open]')
        .forEach((menu) => {
          if (!menu.contains(target)) {
            menu.open = false
          }
        })
    }
    document.addEventListener('click', closeMenusOnOutsideClick)

    if (!workspaceCanvas) {
      return () => document.removeEventListener('click', closeMenusOnOutsideClick)
    }

    const observer = new ResizeObserver(() => {
      const target = plotTarget
      if (!target || !plotUrl) {
        return
      }

      if (plotResizeTimer !== undefined) {
        window.clearTimeout(plotResizeTimer)
      }
      plotResizeTimer = window.setTimeout(() => {
        plotResizeTimer = undefined
        void requestPlot(target, true)
      }, 200)
    })
    observer.observe(workspaceCanvas)

    return () => {
      document.removeEventListener('click', closeMenusOnOutsideClick)
      observer.disconnect()
      if (plotResizeTimer !== undefined) {
        window.clearTimeout(plotResizeTimer)
      }
    }
  })

  async function loadElements() {
    try {
      const response = await fetch('/api/elements')
      if (!response.ok) {
        throw new Error(`PyPO server returned HTTP ${response.status}`)
      }

      const data: unknown = await response.json()
      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements)
      ) {
        throw new Error('PyPO server returned an invalid elements response')
      }

      elements = data.elements
      if (!currentSystemName && elements.length) {
        unsavedChanges = true
      }
    } catch (error) {
      console.error('Unable to load PyPO elements:', error)
    }
  }

  async function refreshSavedSystems() {
    try {
      const response = await fetch('/api/systems')
      if (!response.ok) {
        throw new Error(`PyPO server returned HTTP ${response.status}`)
      }

      const data: unknown = await response.json()
      if (
        typeof data !== 'object' ||
        data === null ||
        !('systems' in data) ||
        !isStringArray(data.systems) ||
        !('current' in data) ||
        typeof data.current !== 'string'
      ) {
        throw new Error('PyPO server returned an invalid systems response')
      }

      savedSystems = data.systems
      currentSystemName = data.current
      if (!currentSystemName && elements.length) {
        unsavedChanges = true
      }
      if (!selectedSystemName && savedSystems.length) {
        selectedSystemName = savedSystems[0]
      }
    } catch (error) {
      systemActionError = error instanceof Error ? error.message : 'Unable to load saved systems.'
      console.error('Unable to load saved PyPO systems:', error)
    }
  }

  function getPlotSize() {
    if (!workspaceCanvas) {
      return 600
    }

    const availableWidth =
      workspaceCanvas.clientWidth - workspacePadding - webaggHorizontalGutter
    const availableHeight =
      workspaceCanvas.clientHeight - workspacePadding - webaggVerticalGutter
    return Math.max(
      minPlotSize,
      Math.min(maxPlotSize, Math.floor(Math.min(availableWidth, availableHeight))),
    )
  }

  function showElementPlot(name: string) {
    const target: PlotTarget = { kind: 'element', name }
    plotTarget = target
    void requestPlot(target)
  }

  function showFramePlot(name: string) {
    const target: PlotTarget = { kind: 'frame', name }
    plotTarget = target
    void requestPlot(target)
  }

  function showSystemPlot() {
    const target: PlotTarget = { kind: 'system' }
    plotTarget = target
    void requestPlot(target)
  }

  async function requestPlot(target: PlotTarget, keepExisting = false) {
    const requestId = ++plotRequestId
    const endpoint =
      target.kind === 'system'
        ? '/api/system/plot'
        : target.kind === 'frame'
          ? '/api/frames/plot'
          : '/api/elements/plot'
    const label = target.kind === 'system' ? 'the system' : target.name
    plotStatus = keepExisting
      ? 'Resizing the interactive plot…'
      : `Loading interactive plot for ${label}…`
    plotError = false
    if (!keepExisting) {
      plotUrl = ''
    }

    try {
      const data = await postJson(endpoint, {
          ...(target.kind !== 'system' ? { name: target.name } : {}),
          size: getPlotSize(),
      })
      if (typeof data !== 'object' || data === null || !('url' in data) || typeof data.url !== 'string') {
        throw new Error('PyPO server returned an invalid plot response')
      }
      if (requestId !== plotRequestId) {
        return
      }
      plotUrl = data.url
      plotStatus = `Connecting to the interactive plot for ${label}…`
    } catch (error) {
      if (requestId !== plotRequestId) {
        return
      }
      plotStatus = error instanceof Error ? error.message : 'Unable to create the PyPO plot.'
      plotError = true
    }
  }

  function onPlotFrameLoad(event: Event) {
    if (event.currentTarget instanceof HTMLIFrameElement && event.currentTarget.src === plotUrl) {
      plotStatus = ''
    }
  }

  async function removeElement(
    name: string,
    category: ElementCategory,
    event: MouseEvent,
  ) {
    event.currentTarget instanceof HTMLElement &&
      event.currentTarget.closest('details')?.removeAttribute('open')
    if (removingElement) {
      return
    }
    if (!window.confirm(`Remove ${category} "${name}" from the system?`)) {
      return
    }

    removingElement = `${category}:${name}`
    removalError = ''
    try {
      const data = await postJson('/api/elements/remove', { name, category })
      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements)
      ) {
        throw new Error('PyPO server returned an invalid removal response')
      }

      elements = data.elements
      unsavedChanges = true
      if (transformTarget?.name === name && transformTarget.category === category) {
        transformTarget = null
        transformError = ''
      }

      const activePlot = plotTarget
      const removedPlot =
        activePlot !== null &&
        activePlot.kind !== 'system' &&
        activePlot.name === name &&
        ((category === 'reflector' && activePlot.kind === 'element') ||
          (category === 'frame' && activePlot.kind === 'frame'))
      if (removedPlot) {
        plotRequestId += 1
        plotTarget = null
        plotUrl = ''
        plotStatus = ''
        plotError = false
      } else if (activePlot) {
        void requestPlot(activePlot)
      }
    } catch (error) {
      removalError = error instanceof Error ? error.message : 'Unable to remove the element.'
    } finally {
      removingElement = null
    }
  }

  function openSaveDialog() {
    systemActionError = ''
    systemNameInput = currentSystemName || 'MySystem'
    systemDialog = 'save'
  }

  async function openLoadDialog() {
    systemActionError = ''
    await refreshSavedSystems()
    if (!selectedSystemName && savedSystems.length) {
      selectedSystemName = savedSystems[0]
    }
    systemDialog = 'load'
  }

  async function saveSystem(event: SubmitEvent) {
    event.preventDefault()
    systemActionError = ''
    const name = systemNameInput.trim()
    if (!/^[A-Za-z0-9_-]{1,128}$/.test(name)) {
      systemActionError =
        'Use 1–128 letters, numbers, underscores, or hyphens for the system name.'
      return
    }

    const overwrite = savedSystems.includes(name)
    if (overwrite && !window.confirm(`Replace the saved system "${name}"?`)) {
      return
    }

    systemActionBusy = true
    try {
      const data = await postJson('/api/system/save', { name, overwrite })
      if (
        typeof data !== 'object' ||
        data === null ||
        !('systems' in data) ||
        !isStringArray(data.systems) ||
        !('current' in data) ||
        typeof data.current !== 'string'
      ) {
        throw new Error('PyPO server returned an invalid save response')
      }

      savedSystems = data.systems
      currentSystemName = data.current
      unsavedChanges = false
      systemDialog = ''
    } catch (error) {
      systemActionError = error instanceof Error ? error.message : 'Unable to save the system.'
    } finally {
      systemActionBusy = false
    }
  }

  async function loadSystem(event: SubmitEvent) {
    event.preventDefault()
    systemActionError = ''
    if (!selectedSystemName) {
      systemActionError = 'Select a saved system to load.'
      return
    }
    if (
      unsavedChanges &&
      !window.confirm('Discard unsaved changes and load the selected system?')
    ) {
      return
    }

    systemActionBusy = true
    try {
      const data = await postJson('/api/system/load', { name: selectedSystemName })
      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements) ||
        !('systems' in data) ||
        !isStringArray(data.systems) ||
        !('current' in data) ||
        typeof data.current !== 'string'
      ) {
        throw new Error('PyPO server returned an invalid load response')
      }

      elements = data.elements
      savedSystems = data.systems
      currentSystemName = data.current
      unsavedChanges = false
      reflectorsOpen = true
      framesOpen = true
      plotTarget = null
      plotUrl = ''
      plotStatus = ''
      plotError = false
      systemDialog = ''
    } catch (error) {
      systemActionError = error instanceof Error ? error.message : 'Unable to load the system.'
    } finally {
      systemActionBusy = false
    }
  }

  function closeSystemDialog() {
    if (systemActionBusy) {
      return
    }
    systemDialog = ''
    systemActionError = ''
  }

  function openTransformForm(
    name: string,
    category: ElementCategory,
    event: MouseEvent,
  ) {
    event.currentTarget instanceof HTMLElement &&
      event.currentTarget.closest('details')?.removeAttribute('open')
    formOpen = false
    rayTraceOpen = false
    transformTarget = { name, category }
    transformOperation = 'translation'
    transformMode = 'relative'
    transformError = ''
  }

  function closeTransformForm() {
    if (transforming) {
      return
    }
    transformTarget = null
    transformError = ''
  }

  function openRayTraceForm(event: MouseEvent) {
    event.currentTarget instanceof HTMLElement &&
      event.currentTarget.closest('details')?.removeAttribute('open')
    formOpen = false
    transformTarget = null
    rayTraceError = ''
    rayTraceOpen = true
  }

  function closeRayTraceForm() {
    if (rayTracing) {
      return
    }
    rayTraceOpen = false
    rayTraceError = ''
  }

  async function propagateRays(event: SubmitEvent) {
    event.preventDefault()
    rayTraceError = ''
    if (!rayTraceFormElement) {
      rayTraceError = 'Open the ray-tracing form before submitting.'
      return
    }
    if (!frameElements.length || !rayTraceTargets.length) {
      rayTraceError = 'Add an input frame and a target reflector before tracing rays.'
      return
    }

    rayTracing = true
    try {
      const formData = new FormData(rayTraceFormElement)
      const readText = (field: string) => {
        const value = formData.get(field)
        if (typeof value !== 'string' || !value.trim()) {
          throw new Error(`${field} is required.`)
        }
        return value.trim()
      }
      const readNumber = (field: string, integer = false) => {
        const value = formData.get(field)
        if (typeof value !== 'string' || !value.trim()) {
          throw new Error(`${field} is required.`)
        }
        const number = Number(value)
        if (!Number.isFinite(number) || (integer && !Number.isInteger(number))) {
          throw new Error(`${field} must be a valid ${integer ? 'integer' : 'number'}.`)
        }
        return number
      }
      const device = readText('device')
      if (device !== 'CPU' && device !== 'GPU') {
        throw new Error('Select CPU or GPU hardware.')
      }

      const data = await postJson('/api/raytrace', {
        fr_in: readText('fr_in'),
        t_name: readText('t_name'),
        fr_out: readText('fr_out'),
        tol: readNumber('tol'),
        nThreads: readNumber('nThreads', true),
        t0: readNumber('t0'),
        device,
      })
      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements) ||
        !('output' in data) ||
        typeof data.output !== 'string'
      ) {
        throw new Error('PyPO server returned an invalid ray-tracing response')
      }

      elements = data.elements
      framesOpen = true
      unsavedChanges = true
      rayTraceOpen = false
    } catch (error) {
      rayTraceError = error instanceof Error ? error.message : 'Unable to propagate rays.'
    } finally {
      rayTracing = false
    }
  }

  function readTransformVector(formData: FormData, field: 'vector' | 'pivot') {
    const values = formData.getAll(field)
    if (values.length !== 3 || values.some((value) => typeof value !== 'string' || value.trim() === '')) {
      throw new Error(`${field} requires three values.`)
    }
    return values.map((value) => {
      const number = Number(value)
      if (!Number.isFinite(number)) {
        throw new Error(`${field} must contain valid numbers.`)
      }
      return number
    })
  }

  async function applyTransformation(event: SubmitEvent) {
    event.preventDefault()
    transformError = ''
    if (!transformTarget || !transformFormElement) {
      transformError = 'Select an element or frame to transform.'
      return
    }

    transforming = true
    const previousPlotTarget = plotTarget
    try {
      const formData = new FormData(transformFormElement)
      const payload: Record<string, unknown> = {
        name: transformTarget.name,
        category: transformTarget.category,
        operation: transformOperation,
        mode: transformMode,
        vector: readTransformVector(formData, 'vector'),
      }
      if (transformOperation === 'rotation') {
        payload.pivot = readTransformVector(formData, 'pivot')
      }

      const data = await postJson('/api/elements/transform', payload)
      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements)
      ) {
        throw new Error('PyPO server returned an invalid transformation response')
      }

      elements = data.elements
      unsavedChanges = true
      transformTarget = null
      transformError = ''
      if (previousPlotTarget) {
        void requestPlot(previousPlotTarget)
      } else {
        plotUrl = ''
        plotStatus = ''
        plotError = false
      }
    } catch (error) {
      transformError = error instanceof Error ? error.message : 'Unable to transform the element.'
    } finally {
      transforming = false
    }
  }

  function getFormPayload(): Record<string, unknown> {
    if (!formElement || !elementKind) {
      throw new Error('Select an element type first.')
    }
    if (elementKind === 'quadric' && !quadricType) {
      throw new Error('Select a quadric surface type first.')
    }

    const formData = new FormData(formElement)
    const payload: Record<string, unknown> = { kind: elementKind }
    if (elementKind === 'quadric') {
      payload.type = quadricType
    }
    const groupedValues = new Map<string, string[]>()

    for (const [name, value] of formData.entries()) {
      if (
        typeof value !== 'string' ||
        name === 'type' ||
        name === 'flip' ||
        name === 'error_checkbox' ||
        name === 'seed_mode'
      ) {
        continue
      }

      const values = groupedValues.get(name) ?? []
      values.push(value)
      groupedValues.set(name, values)
    }

    for (const [name, values] of groupedValues) {
      if (vectorFields.has(name)) {
        payload[name] = values.map((value) => {
          if (value.trim() === '') {
            throw new Error(`${name} requires values in every field.`)
          }
          const number = Number(value)
          if (!Number.isFinite(number)) {
            throw new Error(`${name} must contain valid numbers.`)
          }
          if (integerFields.has(name) && !Number.isInteger(number)) {
            throw new Error(`${name} values must be integers.`)
          }
          return number
        })
      } else if (scalarFields.has(name)) {
        const value = values[0]
        if (value.trim() === '') {
          throw new Error(`${name} is required.`)
        }
        const number = Number(value)
        if (!Number.isFinite(number)) {
          throw new Error(`${name} must be a valid number.`)
        }
        if (integerFields.has(name) && !Number.isInteger(number)) {
          throw new Error(`${name} must be an integer.`)
        }
        payload[name] = number
      } else {
        payload[name] = values[0]
      }
    }

    if (elementKind === 'plane' || elementKind === 'quadric') {
      payload.flip = formData.has('flip')
      payload.surface_error = formData.has('error_checkbox')
    }
    return payload
  }

  async function addElement(event: SubmitEvent) {
    event.preventDefault()
    addError = ''
    addingElement = true

    try {
      const data = await postJson('/api/elements', getFormPayload())

      if (
        typeof data !== 'object' ||
        data === null ||
        !('elements' in data) ||
        !isElementSummaryArray(data.elements)
      ) {
        throw new Error('PyPO server returned an invalid elements response')
      }

      elements = data.elements
      unsavedChanges = true
      if (elementKind === 'tube' || elementKind === 'gaussian') {
        framesOpen = true
      } else {
        reflectorsOpen = true
      }
      clearForm()
      formOpen = false
    } catch (error) {
      addError = error instanceof Error ? error.message : 'Unable to add the PyPO element.'
    } finally {
      addingElement = false
    }
  }

  function selectType(value: string) {
    if (value === 'Parabola' || value === 'Hyperbola' || value === 'Ellipse') {
      quadricType = value
      elementName = value
    } else {
      quadricType = ''
      elementName = ''
    }

    parameterMode = ''
    gridMode = ''
    orientation = ''
    surfaceError = false
  }

  function openAddForm(kind: AddElementKind, event: MouseEvent) {
    event.currentTarget instanceof HTMLElement &&
      event.currentTarget.closest('details')?.removeAttribute('open')
    formElement?.reset()
    transformTarget = null
    rayTraceOpen = false
    elementKind = kind
    formOpen = true
    quadricType = ''
    parameterMode = ''
    gridMode = ''
    orientation = ''
    surfaceError = false
    seedMode = 'random'
    if (kind === 'plane') {
      elementName = 'Plane'
    } else if (kind === 'tube') {
      elementName = 'TubeFrame'
    } else if (kind === 'gaussian') {
      elementName = 'GaussianFrame'
    } else {
      elementName = ''
    }
  }

  function clearForm() {
    formElement?.reset()
    elementKind = ''
    quadricType = ''
    parameterMode = ''
    gridMode = ''
    elementName = ''
    orientation = ''
    surfaceError = false
    seedMode = 'random'
  }
</script>

<svelte:head>
  <title>PyPO Workspace</title>
</svelte:head>

<div class="app-shell">
  <header class="app-toolbar">
    <a class="app-brand" href="/" aria-label="PyPO workspace home">
      <span class="brand-name">PyPO</span>
      <span class="brand-divider" aria-hidden="true"></span>
      <span class="brand-section">Workspace</span>
    </a>

    <div class="system-status">
      <span class="system-name">{currentSystemName || 'Untitled system'}</span>
      <span class:unsaved={unsavedChanges} class="save-status" role="status">
        <span class="status-dot" aria-hidden="true"></span>
        {unsavedChanges
          ? 'Unsaved changes'
          : currentSystemName
            ? 'All changes saved'
            : 'Not saved'}
      </span>
    </div>

    <nav class="system-actions" aria-label="System actions">
      <button class="toolbar-button" type="button" onclick={openSaveDialog}>Save</button>
      <button class="toolbar-button" type="button" onclick={openLoadDialog}>Load</button>
      <button class="toolbar-button plot-system-button" type="button" onclick={showSystemPlot}>
        Plot system
      </button>
    </nav>
  </header>

  <div class="workspace">
  <aside class="element-pane" aria-label="Element palette">
    <div class="element-pane-header">
      <h1>Elements</h1>
      <details class="add-menu">
        <summary class="add-button">
          <span aria-hidden="true">+</span>
          Add
        </summary>
        <div class="add-menu-options">
          <section aria-label="Reflector types">
            <h2>Reflector</h2>
            <button type="button" onclick={(event) => openAddForm('plane', event)}>Plane</button>
            <button type="button" onclick={(event) => openAddForm('quadric', event)}>Quadric surface</button>
          </section>
          <section aria-label="Raytrace frame types">
            <h2>Raytrace frame</h2>
            <button type="button" onclick={(event) => openAddForm('tube', event)}>Tube</button>
            <button type="button" onclick={(event) => openAddForm('gaussian', event)}>Gaussian</button>
          </section>
          <section aria-label="Ray tracing">
            <h2>Ray tracing</h2>
            <button type="button" onclick={openRayTraceForm}>Propagate rays</button>
          </section>
        </div>
      </details>
    </div>

    {#if removalError}
      <p class="form-error element-action-error" role="alert">{removalError}</p>
    {/if}

    <section class="accordion">
      <button
        class="accordion-trigger"
        aria-expanded={reflectorsOpen}
        aria-controls="reflector-elements"
        onclick={() => (reflectorsOpen = !reflectorsOpen)}
      >
        <svg
          class:collapsed={!reflectorsOpen}
          class="chevron"
          viewBox="0 0 16 16"
          fill="none"
          aria-hidden="true"
        >
          <path d="m4 6 4 4 4-4" stroke="currentColor" stroke-width="1.5" />
        </svg>
        <span class="accordion-label">Reflectors</span>
        <span class="item-count">{reflectorElements.length}</span>
      </button>

      <div id="reflector-elements" class="accordion-content" role="list" hidden={!reflectorsOpen}>
        {#each reflectorElements as element (element.name)}
          <div class="element-widget reflector-widget" role="listitem">
            <span class="element-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none">
                <path d="M7 3c7 3 7 15 0 18" stroke="currentColor" stroke-width="1.6" />
                <path d="M9 5 18 2M10.5 8.5 20 7M11 12h10M10.5 15.5 20 17M9 19l9 3" stroke="currentColor" stroke-width="1.2" />
              </svg>
            </span>
            <span class="element-details">
              <span class="element-name">{element.name}</span>
              <span class="element-type">{element.type}</span>
            </span>
            <details class="element-menu">
              <summary aria-label={`Actions for ${element.name}`}>
                <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                  <circle cx="3" cy="8" r="1.2" />
                  <circle cx="8" cy="8" r="1.2" />
                  <circle cx="13" cy="8" r="1.2" />
                </svg>
              </summary>
              <div class="element-menu-options" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onclick={(event) => {
                    event.currentTarget.closest('details')?.removeAttribute('open')
                    showElementPlot(element.name)
                  }}
                >
                  Plot
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onclick={(event) => openTransformForm(element.name, 'reflector', event)}
                >
                  Transform
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={removingElement !== null}
                  onclick={(event) => removeElement(element.name, 'reflector', event)}
                >
                  {removingElement === `reflector:${element.name}` ? 'Removing…' : 'Remove'}
                </button>
              </div>
            </details>
          </div>
        {:else}
          <p class="empty-elements">No reflectors yet</p>
        {/each}
      </div>
    </section>

    <section class="accordion">
      <button
        class="accordion-trigger"
        aria-expanded={framesOpen}
        aria-controls="raytrace-frame-elements"
        onclick={() => (framesOpen = !framesOpen)}
      >
        <svg
          class:collapsed={!framesOpen}
          class="chevron"
          viewBox="0 0 16 16"
          fill="none"
          aria-hidden="true"
        >
          <path d="m4 6 4 4 4-4" stroke="currentColor" stroke-width="1.5" />
        </svg>
        <span class="accordion-label">Raytrace Frames</span>
        <span class="item-count">{frameElements.length}</span>
      </button>

      <div
        id="raytrace-frame-elements"
        class="accordion-content"
        role="list"
        hidden={!framesOpen}
      >
        {#each frameElements as element (element.name)}
          <div class="element-widget frame-widget" role="listitem">
            <span class="element-icon" aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none">
                <path d="M3 12h18M12 3v18M5.5 5.5l13 13m0-13-13 13" stroke="currentColor" stroke-width="1.35" />
                <circle cx="12" cy="12" r="3" stroke="currentColor" stroke-width="1.35" />
              </svg>
            </span>
            <span class="element-details">
              <span class="element-name">{element.name}</span>
              <span class="element-type">{element.type}</span>
            </span>
            <details class="element-menu">
              <summary aria-label={`Actions for ${element.name}`}>
                <svg viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                  <circle cx="3" cy="8" r="1.2" />
                  <circle cx="8" cy="8" r="1.2" />
                  <circle cx="13" cy="8" r="1.2" />
                </svg>
              </summary>
              <div class="element-menu-options" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  onclick={(event) => {
                    event.currentTarget.closest('details')?.removeAttribute('open')
                    showFramePlot(element.name)
                  }}
                >
                  Plot
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onclick={(event) => openTransformForm(element.name, 'frame', event)}
                >
                  Transform
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={removingElement !== null}
                  onclick={(event) => removeElement(element.name, 'frame', event)}
                >
                  {removingElement === `frame:${element.name}` ? 'Removing…' : 'Remove'}
                </button>
              </div>
            </details>
          </div>
        {:else}
          <p class="empty-elements">No raytrace frames yet</p>
        {/each}
      </div>
    </section>
  </aside>

  {#if formOpen}
    <aside class="form-pane" aria-label={`Add ${formTitle}`}>
      <div class="form-pane-header">
        <h2>{formTitle}</h2>
        <button
          class="icon-button"
          type="button"
          aria-label="Close form"
          onclick={() => (formOpen = false)}
        >
          ×
        </button>
      </div>

      <form bind:this={formElement} onsubmit={addElement}>
        <div class="form-body">
          {#if elementKind === 'quadric'}
            <label class="form-field">
              <span>Surface type</span>
              <select
                name="type"
                value={quadricType}
                onchange={(event) => selectType(event.currentTarget.value)}
              >
                <option value="">-- Select type --</option>
                <option value="Parabola">Parabola</option>
                <option value="Hyperbola">Hyperbola</option>
                <option value="Ellipse">Ellipse</option>
              </select>
            </label>
          {/if}

          {#if elementKind === 'quadric' && quadricType}
            <label class="form-field">
              <span>Name</span>
              <input name="name" type="text" bind:value={elementName} />
            </label>

            <fieldset class="form-field">
              <legend>Parameter mode</legend>
              <div class="radio-options">
                <label><input type="radio" name="pmode" value="focus" bind:group={parameterMode} /> Focus</label>
                <label><input type="radio" name="pmode" value="manual" bind:group={parameterMode} /> Manual</label>
              </div>
            </fieldset>

            {#if parameterMode === 'focus'}
              {#if quadricType === 'Parabola'}
                <VectorField label="Focus" name="focus_1" count={3} placeholders={['x', 'y', 'z']} />
                <VectorField label="Vertex" name="vertex" count={3} placeholders={['x', 'y', 'z']} />
              {:else}
                <VectorField label="Upper focus xyz" name="focus_1" count={3} placeholders={['x', 'y', 'z']} />
                <VectorField label="Lower focus xyz" name="focus_2" count={3} placeholders={['x', 'y', 'z']} />
                <VectorField label="Eccentricity" name="ecc" count={1} />
              {/if}
            {:else if parameterMode === 'manual'}
              <VectorField
                label={quadricType === 'Parabola' ? 'AB coefficients' : 'ABC coefficients'}
                name="coeffs"
                count={quadricType === 'Parabola' ? 2 : 3}
              />
            {/if}

            {#if quadricType === 'Ellipse'}
              <fieldset class="form-field">
                <legend>Major axis orientation</legend>
                <div class="radio-options">
                  <label><input type="radio" name="orient" value="x" bind:group={orientation} /> x</label>
                  <label><input type="radio" name="orient" value="z" bind:group={orientation} /> z</label>
                </div>
              </fieldset>
            {/if}

            <VectorField
              label="Grid size"
              name="gridsize"
              count={2}
              integer={true}
              placeholders={['101', '101']}
            />

            <label class="checkbox-field">
              <input name="flip" type="checkbox" />
              Flip Normal Vectors
            </label>

            <fieldset class="form-field">
              <legend>Grid mode</legend>
              <div class="radio-options">
                <label><input type="radio" name="gmode" value="xy" bind:group={gridMode} /> xy</label>
                <label><input type="radio" name="gmode" value="uv" bind:group={gridMode} /> uv</label>
              </div>
            </fieldset>

            {#if gridMode === 'xy'}
              <VectorField label="X limits" name="lims_x" count={2} />
              <VectorField label="Y limits" name="lims_y" count={2} />
            {:else if gridMode === 'uv'}
              <VectorField label="U limits" name="lims_u" count={2} />
              <VectorField label="V limits" name="lims_v" count={2} defaults={['0', '360']} />
              <VectorField label="XY center" name="gcenter" count={2} defaults={['0', '0']} />
              <VectorField label="UV eccentricity" name="ecc_uv" count={1} defaults={['0']} />
              <VectorField label="UV position angle" name="rot_uv" count={1} defaults={['0']} />
            {/if}

            {#if gridMode}
              <label class="checkbox-field">
                <input
                  name="error_checkbox"
                  type="checkbox"
                  bind:checked={surfaceError}
                />
                Surface error
              </label>

              {#if surfaceError}
                <VectorField label="Surface error RMS" name="rms" count={1} />
                <VectorField label="Surface error seed" name="rms_seed" count={1} integer={true} />
              {/if}
            {/if}
          {:else if elementKind === 'plane'}
            <label class="form-field">
              <span>Name</span>
              <input name="name" type="text" bind:value={elementName} />
            </label>

            <VectorField
              label="Grid size"
              name="gridsize"
              count={2}
              integer={true}
              defaults={['101', '101']}
            />

            <label class="checkbox-field">
              <input name="flip" type="checkbox" />
              Flip Normal Vectors
            </label>

            <fieldset class="form-field">
              <legend>Grid mode</legend>
              <div class="radio-options">
                <label><input type="radio" name="gmode" value="xy" bind:group={gridMode} /> xy</label>
                <label><input type="radio" name="gmode" value="uv" bind:group={gridMode} /> uv</label>
                <label><input type="radio" name="gmode" value="AoE" bind:group={gridMode} /> Azimuth / elevation</label>
              </div>
            </fieldset>

            {#if gridMode === 'xy'}
              <VectorField label="X limits" name="lims_x" count={2} />
              <VectorField label="Y limits" name="lims_y" count={2} />
            {:else if gridMode === 'uv'}
              <VectorField label="U limits" name="lims_u" count={2} />
              <VectorField label="V limits" name="lims_v" count={2} defaults={['0', '360']} />
              <VectorField label="XY center" name="gcenter" count={2} defaults={['0', '0']} />
              <VectorField label="UV eccentricity" name="ecc_uv" count={1} defaults={['0']} />
              <VectorField label="UV position angle" name="rot_uv" count={1} defaults={['0']} />
            {:else if gridMode === 'AoE'}
              <VectorField label="Azimuth limits" name="lims_Az" count={2} />
              <VectorField label="Elevation limits" name="lims_El" count={2} />
            {/if}

            {#if gridMode === 'xy' || gridMode === 'uv'}
              <label class="checkbox-field">
                <input
                  name="error_checkbox"
                  type="checkbox"
                  bind:checked={surfaceError}
                />
                Surface error
              </label>

              {#if surfaceError}
                <VectorField label="Surface error RMS" name="rms" count={1} />
                <VectorField label="Surface error seed" name="rms_seed" count={1} integer={true} />
              {/if}
            {/if}
          {:else if elementKind === 'tube'}
            <label class="form-field">
              <span>Name of frame</span>
              <input name="name" type="text" bind:value={elementName} />
            </label>
            <VectorField label="Number of rays" name="nRays" count={1} integer={true} defaults={['7']} />
            <VectorField label="Number of rings" name="nRing" count={1} integer={true} defaults={['7']} />
            <VectorField label="X-apex angle (degrees)" name="angx0" count={1} defaults={['1']} />
            <VectorField label="Y-apex angle (degrees)" name="angy0" count={1} defaults={['1']} />
            <VectorField label="X radius of outer ring" name="x0" count={1} defaults={['1']} />
            <VectorField label="Y radius of outer ring" name="y0" count={1} defaults={['1']} />
          {:else if elementKind === 'gaussian'}
            <label class="form-field">
              <span>Name of frame</span>
              <input name="name" type="text" bind:value={elementName} />
            </label>
            <VectorField label="Number of rays" name="nRays" count={1} integer={true} defaults={['100']} />
            <VectorField label="Refractive index of medium" name="n" count={1} defaults={['1']} />
            <VectorField label="Wavelength" name="lam" count={1} defaults={['0.01']} />
            <VectorField label="X beamwaist" name="x0" count={1} defaults={['1']} />
            <VectorField label="Y beamwaist" name="y0" count={1} defaults={['1']} />
            <fieldset class="form-field">
              <legend>Random seed</legend>
              <div class="radio-options">
                <label><input type="radio" name="seed_mode" value="random" bind:group={seedMode} /> Random</label>
                <label><input type="radio" name="seed_mode" value="fixed" bind:group={seedMode} /> Fixed</label>
              </div>
            </fieldset>
            {#if seedMode === 'fixed'}
              <VectorField label="Seed value" name="seed" count={1} integer={true} defaults={['1']} />
            {/if}
          {/if}
        </div>

        {#if addError}
          <p class="form-error" role="alert">{addError}</p>
        {/if}

        <div class="form-actions">
          <button class="secondary-button" type="button" onclick={clearForm}>Clear</button>
          <button class="secondary-button" type="button" onclick={() => (formOpen = false)}>
            Close
          </button>
          <button class="add-element-button" type="submit" disabled={addingElement}>
            {addingElement ? 'Adding…' : 'Add'}
          </button>
        </div>
      </form>
    </aside>
  {/if}

  {#if transformTarget}
    <aside class="form-pane" aria-label={`Transform ${transformTarget.name}`}>
      <div class="form-pane-header">
        <h2>Transform {transformTarget.name}</h2>
        <button
          class="icon-button"
          type="button"
          aria-label="Close transformation form"
          onclick={closeTransformForm}
        >
          ×
        </button>
      </div>

      <form bind:this={transformFormElement} onsubmit={applyTransformation}>
        <div class="form-body">
          <fieldset class="form-field">
            <legend>Transformation mode</legend>
            <div class="radio-options">
              <label>
                <input type="radio" name="mode" value="relative" bind:group={transformMode} />
                Relative
              </label>
              <label>
                <input type="radio" name="mode" value="absolute" bind:group={transformMode} />
                Absolute
              </label>
            </div>
          </fieldset>

          <fieldset class="form-field">
            <legend>Transformation type</legend>
            <div class="radio-options">
              <label>
                <input
                  type="radio"
                  name="operation"
                  value="translation"
                  bind:group={transformOperation}
                />
                Translation
              </label>
              <label>
                <input
                  type="radio"
                  name="operation"
                  value="rotation"
                  bind:group={transformOperation}
                />
                Rotation
              </label>
            </div>
          </fieldset>

          <VectorField
            label={transformOperation === 'translation'
              ? 'Translation vector (mm)'
              : 'Rotation vector (degrees)'}
            name="vector"
            count={3}
            defaults={['0', '0', '0']}
          />

          {#if transformOperation === 'rotation'}
            <VectorField
              label="Center of rotation (mm)"
              name="pivot"
              count={3}
              defaults={['0', '0', '0']}
            />
          {/if}
        </div>

        {#if transformError}
          <p class="form-error" role="alert">{transformError}</p>
        {/if}

        <div class="form-actions">
          <button class="secondary-button" type="button" onclick={closeTransformForm}>
            Cancel
          </button>
          <button class="add-element-button" type="submit" disabled={transforming}>
            {transforming ? 'Applying…' : 'Apply'}
          </button>
        </div>
      </form>
    </aside>
  {/if}

  {#if rayTraceOpen}
    <aside class="form-pane" aria-label="Propagate rays">
      <div class="form-pane-header">
        <h2>Propagate rays</h2>
        <button
          class="icon-button"
          type="button"
          aria-label="Close ray-tracing form"
          onclick={closeRayTraceForm}
        >
          ×
        </button>
      </div>

      <form bind:this={rayTraceFormElement} onsubmit={propagateRays}>
        <div class="form-body">
          <label class="form-field">
            <span>Input frame</span>
            <select name="fr_in" required disabled={!frameElements.length}>
              {#each frameElements as frame (frame.name)}
                <option value={frame.name}>{frame.name}</option>
              {/each}
            </select>
          </label>

          <label class="form-field">
            <span>Target surface</span>
            <select name="t_name" required disabled={!rayTraceTargets.length}>
              {#each rayTraceTargets as reflector (reflector.name)}
                <option value={reflector.name}>{reflector.name}</option>
              {/each}
            </select>
          </label>

          <label class="form-field">
            <span>Name of output frame</span>
            <input name="fr_out" type="text" value="RaytraceFrame" required />
          </label>

          <label class="form-field">
            <span>Accuracy</span>
            <input name="tol" type="number" min="0" step="any" value="0.001" required />
          </label>

          <label class="form-field">
            <span>Number of threads</span>
            <input name="nThreads" type="number" min="1" step="1" value="1" required />
          </label>

          <label class="form-field">
            <span>Initial guess</span>
            <input name="t0" type="number" step="any" value="1" required />
          </label>

          <label class="form-field">
            <span>Hardware to use</span>
            <select name="device">
              <option value="CPU">CPU</option>
              <option value="GPU">GPU</option>
            </select>
          </label>

          {#if !frameElements.length}
            <p class="form-hint">Add a raytrace frame to use it as an input.</p>
          {/if}
          {#if !rayTraceTargets.length}
            <p class="form-hint">Add a reflector that supports ray tracing.</p>
          {/if}
        </div>

        {#if rayTraceError}
          <p class="form-error" role="alert">{rayTraceError}</p>
        {/if}

        <div class="form-actions">
          <button class="secondary-button" type="button" onclick={closeRayTraceForm}>
            Cancel
          </button>
          <button
            class="add-element-button"
            type="submit"
            disabled={rayTracing || !frameElements.length || !rayTraceTargets.length}
          >
            {rayTracing ? 'Tracing…' : 'Trace rays'}
          </button>
        </div>
      </form>
    </aside>
  {/if}

  <main
    bind:this={workspaceCanvas}
    class="workspace-canvas"
    aria-label="PyPO plot workspace"
  >
    {#if plotUrl}
      <iframe
        class="plot-frame"
        src={plotUrl}
        title={plotTarget?.kind === 'frame'
          ? 'Interactive Matplotlib raytrace frame plot'
          : 'Interactive Matplotlib system plot'}
        onload={onPlotFrameLoad}
      ></iframe>
      {#if plotStatus}
        <p class:plot-error={plotError} class="plot-status plot-loading" role="status">
          {plotStatus}
        </p>
      {/if}
    {:else if plotStatus}
      <p class:plot-error={plotError} class="plot-status" role="status">
        {plotStatus}
      </p>
    {/if}
  </main>
  </div>

  {#if systemDialog}
    <div class="system-dialog-backdrop">
      <div
        class="system-dialog"
        role="dialog"
        tabindex="-1"
        aria-modal="true"
        aria-labelledby="system-dialog-title"
      >
        <header class="system-dialog-header">
          <div>
            <h2 id="system-dialog-title">
              {systemDialog === 'save' ? 'Save system' : 'Load system'}
            </h2>
            <p>
              {systemDialog === 'save'
                ? 'Save all reflectors, frames, fields, and currents.'
                : 'Load a saved PyPO system into the workspace.'}
            </p>
          </div>
          <button
            class="icon-button"
            type="button"
            aria-label="Close dialog"
            onclick={closeSystemDialog}
          >
            ×
          </button>
        </header>

        {#if systemDialog === 'save'}
          <form onsubmit={saveSystem}>
            <label class="form-field system-dialog-field">
              <span>System name</span>
              <div class="system-name-input">
                <input
                  type="text"
                  bind:value={systemNameInput}
                  maxlength="128"
                  autocomplete="off"
                  required
                />
                <span>.pyposystem</span>
              </div>
            </label>
            {#if systemActionError}
              <p class="form-error system-dialog-error" role="alert">{systemActionError}</p>
            {/if}
            <div class="system-dialog-actions">
              <button class="secondary-button" type="button" onclick={closeSystemDialog}>
                Cancel
              </button>
              <button class="add-element-button" type="submit" disabled={systemActionBusy}>
                {systemActionBusy ? 'Saving…' : 'Save system'}
              </button>
            </div>
          </form>
        {:else}
          <form onsubmit={loadSystem}>
            {#if savedSystems.length}
              <label class="form-field system-dialog-field">
                <span>Saved systems</span>
                <select
                  bind:value={selectedSystemName}
                  disabled={systemActionBusy}
                >
                  {#each savedSystems as savedName (savedName)}
                    <option value={savedName}>{savedName}.pyposystem</option>
                  {/each}
                </select>
              </label>
              {#if unsavedChanges}
                <p class="load-warning">Loading will replace the current unsaved system.</p>
              {/if}
            {:else}
              <p class="empty-systems">No saved systems yet. Save the current system first.</p>
            {/if}
            {#if systemActionError}
              <p class="form-error system-dialog-error" role="alert">{systemActionError}</p>
            {/if}
            <div class="system-dialog-actions">
              <button class="secondary-button" type="button" onclick={closeSystemDialog}>
                Cancel
              </button>
              <button
                class="add-element-button"
                type="submit"
                disabled={systemActionBusy || !savedSystems.length}
              >
                {systemActionBusy ? 'Loading…' : 'Load system'}
              </button>
            </div>
          </form>
        {/if}
      </div>
    </div>
  {/if}
</div>
