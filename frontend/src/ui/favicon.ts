// The icon of the tab: black, or white where the browser is dark.
import dark from '../assets/favicon-dark.svg';
import light from '../assets/favicon.svg';

/**
 * It follows the system and not the theme chosen in the header, which does not reach the
 * bar of the tabs. A media query inside the SVG would do, but Safari ignores it there.
 */
export function startFavicon() {
    const link = document.querySelector<HTMLLinkElement>('link[rel=icon]');
    if (link === null) return;
    const query = matchMedia('(prefers-color-scheme: dark)');
    const show = () => { link.href = query.matches ? dark : light; };
    show();
    query.addEventListener('change', show);
}
