const INLINE_TAG = /^<\/?(?:a|b|code|del|em|i|s|strong|u)\b/i;

/** Text of an API-sanitized description, for places that cannot hold markup. */
export function plainText(html: string): string {
	return html
		.replace(/<(?:"[^"]*"|[^">])*>/g, (tag) => (INLINE_TAG.test(tag) ? '' : ' '))
		.replace(/&nbsp;/g, ' ')
		.replace(/&lt;/g, '<')
		.replace(/&gt;/g, '>')
		.replace(/&amp;/g, '&')
		.replace(/\s+/g, ' ')
		.trim();
}
