import { EditHistory } from './edit-history';

describe('EditHistory', () => {
  it('undoes and redoes in order', () => {
    const history = new EditHistory();
    history.reset('a');
    history.record('b', 0, false);
    history.record('c', 10_000, false);

    expect(history.undo()).toBe('b');
    expect(history.undo()).toBe('a');
    expect(history.undo()).toBeNull();
    expect(history.redo()).toBe('b');
    expect(history.redo()).toBe('c');
    expect(history.canRedo()).toBeFalse();
  });

  it('merges close keystrokes into a single step', () => {
    const history = new EditHistory(200, 700);
    history.reset('');
    history.record('1', 0);
    history.record('12', 200);
    history.record('123', 400);

    expect(history.undo()).toBe('');
    expect(history.canUndo()).toBeFalse();
  });

  it('keeps a gesture apart, even right after a keystroke', () => {
    const history = new EditHistory(200, 700);
    history.reset('');
    history.record('1', 0);
    history.record('1 L', 100, false);

    expect(history.undo()).toBe('1');
  });

  it('forgets what was to redo after a new change', () => {
    const history = new EditHistory();
    history.reset('a');
    history.record('b', 0, false);
    history.undo();
    history.record('c', 10_000, false);

    expect(history.canRedo()).toBeFalse();
    expect(history.undo()).toBe('a');
  });

  it('does not record an identical state', () => {
    const history = new EditHistory();
    history.reset('a');

    expect(history.record('a')).toBeFalse();
    expect(history.canUndo()).toBeFalse();
  });

  it('bounds its length', () => {
    const history = new EditHistory(2);
    history.reset('0');
    for (const [index, state] of ['1', '2', '3'].entries()) {
      history.record(state, index * 10_000, false);
    }

    expect(history.undo()).toBe('2');
    expect(history.undo()).toBe('1');
    expect(history.undo()).toBeNull();
  });
});
