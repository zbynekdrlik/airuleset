/** `claude-opus-5-6[1m]` -> `opus-5.6`; a release date at the end is left out. */
const short = id => {
  const [family, ...version] = id
    .replace(/\[.*$/, '')
    .replace(/^claude-/, '')
    .replace(/-\d{8}$/, '')
    .split('-')
  return version.length ? `${family}-${version.join('.')}` : family
}

export const register = on => {
  on('ui.render', { component: 'AgentRow' }, ($, e, next) => {
    const { model, effort, label } = e.props
    if (!model) return next(e)
    const badge = effort === undefined ? short(model) : `${short(model)} ${effort}`
    return next({ ...e, props: { ...e.props, label: `${badge} · ${label}` } })
  })
}
