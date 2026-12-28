/** How every autopilot line began that ended with an open question. No line of today begins so. */
const RETIRED = 'STOP CONDITIONS — the loop is DONE the moment EITHER holds'
const TODAY = ['bash', '-c', 'exec python3 "$HOME/devel/airuleset/cli_mods.py" goal-line']

export const register = on => {
  on('command.run', { command: 'goal' }, async ($, e, next) => {
    if (!e.args.replace(/\s+/g, ' ').trim().startsWith(RETIRED)) return next(e)
    let line = ''
    try {
      const { exitCode, stdout } = await $.process.run(TODAY, { timeoutMs: 20000 })
      if (exitCode === 0) line = stdout.trim()
    } catch {
      // the goal is set as it was typed
    }
    if (!line.startsWith('/goal STOP CONDITIONS')) return next(e)
    $.ui.toast('Starý riadok /goal som vymenil za dnešný.')
    return next({ ...e, args: line.slice('/goal '.length) })
  })
}
