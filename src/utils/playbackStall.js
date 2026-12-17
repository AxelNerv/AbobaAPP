// Multiple samples are necessary: normal buffering, pause, seek and a new
// episode starting at zero must not immediately recreate the iframe.
export const createPlaybackStallDetector = () => {
  let previous = null
  let stalledSince = null
  let startingSince = null
  let wasPlaying = false
  return {
    reset() {
      previous = null
      stalledSince = null
      startingSince = null
      wasPlaying = false
    },
    startupFailed(state, now) {
      if (!state || wasPlaying || state.ended || (!state.error && state.readyState >= 2) ||
          (state.paused && !state.error && state.readyState >= 1)) {
        startingSince = null
        return false
      }
      // Some failed starts return to paused without an HTMLMediaElement error.
      // Only count that if we already saw play and it still has no metadata.
      if (!state.paused || state.pendingPlay) startingSince ??= now
      return startingSince !== null && now - startingSince >= 30_000
    },
    sample(state, now) {
      if (!state) { this.reset(); return false }
      const advancing = previous !== null && Math.abs(state.time - previous) > 0.25
      previous = state.time
      if (advancing && !state.paused && !state.ended) wasPlaying = true
      if (advancing || state.ended || (state.paused && !state.error)) {
        stalledSince = null
        return false
      }
      // Never reload an untouched play screen or a user's paused video.
      if (!wasPlaying) return false
      stalledSince ??= now
      return now - stalledSince >= 45_000
    }
  }
}
