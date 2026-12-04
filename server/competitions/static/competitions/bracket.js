document.querySelectorAll('.cw-bracket').forEach((bracket) => {
  const namespace = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(namespace, 'svg');
  svg.setAttribute('class', 'cw-bracket-lines');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  bracket.prepend(svg);

  const matches = new Map(
    Array.from(bracket.querySelectorAll('[data-match-id]'), (match) => [
      match.dataset.matchId,
      match,
    ]),
  );
  // Loser drops are named in their slot ("Loser of M5"), not drawn.
  const routes = Array.from(
    bracket.querySelectorAll('[data-source-outcome="WINNER"]'),
  ).flatMap((slot) => {
    const source = matches.get(slot.dataset.sourceMatch);
    if (!source) return [];
    const target = slot.closest('[data-match-id]');
    const path = document.createElementNS(namespace, 'path');
    path.dataset.source = source.dataset.matchId;
    path.dataset.match = target.dataset.matchId;
    path.dataset.position = slot.dataset.position;
    path.dataset.outcome = slot.dataset.sourceOutcome;
    path.classList.toggle('is-auto', source.classList.contains('cw-match-auto'));
    path.classList.toggle('is-decided', !!source.querySelector('.cw-slot-winner'));
    svg.append(path);
    return [{ source, slot, path }];
  });

  function draw() {
    const origin = bracket.getBoundingClientRect();
    const gap = parseFloat(getComputedStyle(bracket).columnGap) || 0;
    svg.setAttribute('width', origin.width);
    svg.setAttribute('height', origin.height);
    svg.setAttribute('viewBox', `0 0 ${origin.width} ${origin.height}`);
    routes.forEach(({ source, slot, path }) => {
      const sourceSlots = source.querySelector('.cw-slots').getBoundingClientRect();
      const slotBox = slot.getBoundingClientRect();
      const startX = source.getBoundingClientRect().right - origin.left;
      const startY = sourceSlots.top + sourceSlots.height / 2 - origin.top;
      const endX = slotBox.left - origin.left;
      const endY = slotBox.top + slotBox.height / 2 - origin.top;
      // Turn in the gap just before the target, so routes that skip a column run straight.
      const turnX = endX - gap / 2;
      path.setAttribute('d', `M ${startX} ${startY} H ${turnX} V ${endY} H ${endX}`);
    });
  }

  let frame;
  const observer = new ResizeObserver(() => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(draw);
  });
  observer.observe(bracket);
  bracket
    .querySelectorAll('.cw-match, .cw-round-heading')
    .forEach((element) => observer.observe(element));

  // Pointing at a match marks the matches its entrants come from.
  let marked = [];
  function mark(match) {
    marked.forEach((element) => element.classList.remove('is-source'));
    marked = match
      ? Array.from(match.querySelectorAll('[data-source-match]'), (slot) =>
          matches.get(slot.dataset.sourceMatch),
        ).filter(Boolean)
      : [];
    marked.forEach((element) => element.classList.add('is-source'));
  }
  bracket.addEventListener('pointerover', (event) =>
    mark(event.target.closest('[data-match-id]')),
  );
  bracket.addEventListener('pointerleave', () => mark(null));
  bracket.addEventListener('focusin', (event) =>
    mark(event.target.closest('[data-match-id]')),
  );
  bracket.addEventListener('focusout', () => mark(null));
});
