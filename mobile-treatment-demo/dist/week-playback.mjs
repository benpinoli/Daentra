const dayDuration = 3400;

export function setupWeekPlayback({ mapFrame, play, weekdayButtons, showDay, drawDay, transitionDuration, initialDay = 0 }) {
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  let day = initialDay;
  let previousDay = day;
  let elapsed = 0;
  let playing = !reducedMotion.matches;
  let inView = false;
  let ready = false;
  let frame;
  let lastFrame;
  let shownProgress;

  function paint(progress) {
    if (ready && progress !== shownProgress) {
      drawDay(day, previousDay, progress);
      shownProgress = progress;
    }
  }

  function selectDay(nextDay, progress = 1) {
    previousDay = day;
    day = nextDay;
    weekdayButtons.forEach((button, index) => button.setAttribute('aria-pressed', String(index === day)));
    showDay(day);
    shownProgress = undefined;
    paint(progress);
  }

  function tick(time) {
    elapsed += time - (lastFrame ?? time);
    lastFrame = time;
    if (elapsed >= dayDuration) {
      elapsed = 0;
      selectDay((day + 1) % weekdayButtons.length, reducedMotion.matches ? 1 : 0);
    }
    paint(reducedMotion.matches ? 1 : Math.min(elapsed / transitionDuration, 1));
    frame = requestAnimationFrame(tick);
  }

  function syncPlayback() {
    play.textContent = ready && playing ? 'Pause' : 'Play';
    if (ready && playing && inView && !document.hidden) {
      frame ??= requestAnimationFrame(tick);
    } else {
      cancelAnimationFrame(frame);
      frame = undefined;
      lastFrame = undefined;
    }
  }

  selectDay(day);
  for (const [index, button] of weekdayButtons.entries()) {
    button.disabled = false;
    button.addEventListener('click', () => {
      elapsed = 0;
      playing = false;
      syncPlayback();
      selectDay(index);
    });
  }

  play.addEventListener('click', () => {
    playing = !playing;
    syncPlayback();
  });
  document.addEventListener('visibilitychange', syncPlayback);
  reducedMotion.addEventListener('change', () => {
    if (reducedMotion.matches) {
      playing = false;
      paint(1);
    }
    syncPlayback();
  });
  new IntersectionObserver(([entry]) => {
    inView = entry.intersectionRatio >= .55;
    syncPlayback();
  }, { threshold: .55 }).observe(mapFrame);

  return () => {
    ready = true;
    play.disabled = false;
    paint(1);
    syncPlayback();
  };
}
