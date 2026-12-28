import { Fragment } from 'react';

/** Up to three names in a sentence, and how many more there are. */
export function Names({ names, more = 0 }: { names: string[]; more?: number }) {
  const shown = names.slice(0, 3);
  const rest = names.length - shown.length + more;
  return shown.map((name, index) => (
    <Fragment key={index}>
      {index > 0 && (index === shown.length - 1 && !rest ? ' and ' : ', ')}
      <code>{name}</code>
      {index === shown.length - 1 && rest > 0 && ` and ${rest} more`}
    </Fragment>
  ));
}
