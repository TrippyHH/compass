export function Icon({ name, ...props }) {
  return (
    <span className="material-symbols-rounded" aria-hidden="true" {...props}>
      {name}
    </span>
  );
}
