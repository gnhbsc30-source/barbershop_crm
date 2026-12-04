import type {ReactNode} from 'react';

export function OwnerLink({base, target, navigate, children, className}: {
  base: string; target: string; navigate: (target: string) => void; children: ReactNode; className?: string;
}) {
  const href = base + (target ? '/' + target : '');
  return <a href={href} className={className} onClick={event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(target);
  }}>{children}</a>;
}
