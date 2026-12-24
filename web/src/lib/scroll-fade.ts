/** Marks a sideways scroller while it hides content on the right; layout.css fades that edge. */
export function scrollFade(scroller: HTMLElement): () => void {
	const update = () =>
		scroller.toggleAttribute(
			'data-hides-more',
			scroller.scrollWidth - scroller.clientWidth - scroller.scrollLeft > 1
		);
	const observer = new ResizeObserver(update);
	observer.observe(scroller);
	if (scroller.firstElementChild) observer.observe(scroller.firstElementChild);
	scroller.addEventListener('scroll', update, { passive: true });
	return () => {
		observer.disconnect();
		scroller.removeEventListener('scroll', update);
	};
}
