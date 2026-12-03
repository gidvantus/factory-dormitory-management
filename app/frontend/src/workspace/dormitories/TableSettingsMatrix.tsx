import { useId } from 'react';
import styles from './TableSettingsMatrix.module.css';

export interface TableSettingsGroup {
  title: string;
  rows: {
    label: string;
    description: string;
    checked: boolean;
    onChange: (enabled: boolean) => void;
  }[];
}

export function TableSettingsMatrix({
  groups,
  disabled = false,
}: {
  groups: TableSettingsGroup[];
  disabled?: boolean;
}): JSX.Element {
  const id = useId();
  return (
    <div className={styles.frame}>
      <table className={styles.matrix} aria-label="Настройки таблицы">
        <thead>
          <tr>
            <th scope="col">Настройка</th>
            <th scope="col" className={styles.effect}>
              Что меняется
            </th>
            <th scope="col">Включено</th>
          </tr>
        </thead>
        {groups.map(({ title, rows }, groupIndex) => (
          <tbody key={title} aria-label={title}>
            <tr className={styles.group}>
              <th colSpan={2} scope="rowgroup">
                {title}
              </th>
              <td className={styles.effect} aria-hidden="true" />
            </tr>
            {rows.map(({ label, description, checked, onChange }, rowIndex) => {
              const controlId = `${id}-${groupIndex}-${rowIndex}`;
              return (
                <tr key={label}>
                  <th scope="row">
                    <label className={styles.label} htmlFor={controlId}>
                      {label}
                    </label>
                    <span className={styles.smallEffect} aria-hidden="true">
                      {description}
                    </span>
                  </th>
                  <td className={styles.effect} id={`${controlId}-effect`}>
                    {description}
                  </td>
                  <td>
                    <input
                      id={controlId}
                      type="checkbox"
                      aria-describedby={`${controlId}-effect`}
                      checked={checked}
                      disabled={disabled}
                      onChange={(event) => onChange(event.currentTarget.checked)}
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        ))}
      </table>
    </div>
  );
}
