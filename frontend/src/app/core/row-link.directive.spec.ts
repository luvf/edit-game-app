import { hasOwnClick, opensApart } from './row-link.directive';

describe('hasOwnClick', () => {
  it('leaves links, buttons and checkboxes their own click', () => {
    const row = document.createElement('tr');
    row.innerHTML =
      '<td><a href="/x"><span>nom</span></a></td>' +
      '<td><button>b</button></td>' +
      '<td><div class="p-checkbox"><input type="checkbox" /></div></td>' +
      '<td class="plain">texte</td>';

    expect(hasOwnClick(row.querySelector('a span'))).toBeTrue();
    expect(hasOwnClick(row.querySelector('button'))).toBeTrue();
    expect(hasOwnClick(row.querySelector('.p-checkbox'))).toBeTrue();
    expect(hasOwnClick(row.querySelector('.plain'))).toBeFalse();
    expect(hasOwnClick(null)).toBeFalse();
  });
});

describe('opensApart', () => {
  it('opens apart with Ctrl, Cmd or Shift, like a link', () => {
    expect(opensApart(new MouseEvent('click', { ctrlKey: true }))).toBeTrue();
    expect(opensApart(new MouseEvent('click', { metaKey: true }))).toBeTrue();
    expect(opensApart(new MouseEvent('click', { shiftKey: true }))).toBeTrue();
    expect(opensApart(new MouseEvent('click'))).toBeFalse();
  });
});
