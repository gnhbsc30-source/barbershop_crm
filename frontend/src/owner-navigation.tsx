import type {ReactNode} from 'react';

export function OwnerLink({base, target, navigate, children, className, current, label}: {
  base: string; target: string; navigate: (target: string) => void; children: ReactNode; className?: string; current?: boolean; label?: string;
}) {
  const href = base + (target ? '/' + target : '');
  return <a href={href} className={className} aria-current={current ? "page" : undefined} aria-label={label} onClick={event => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(target);
  }}>{children}</a>;
}
