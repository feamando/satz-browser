// Minimal stub for linkify-it when markdown-it is configured with `linkify: false`.
export default class LinkifyIt {
  set(): this { return this; }
  add(): this { return this; }
  pretest(): boolean { return false; }
  test(): boolean { return false; }
  match(): null { return null; }
  matchAtStart(): null { return null; }
}
