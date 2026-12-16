import styles from './SummaryMetricLabel.module.css';

export function SummaryMetricLabel({
  name,
  accent = false,
}: {
  name: string;
  accent?: boolean;
}): JSX.Element {
  const coverage = /^%\s*укомплектованности$/iu.test(name.trim());

  return (
    <span className={accent ? `${styles.label} ${styles.accent}` : styles.label} title={name}>
      {coverage ? (
        <>
          <span className={styles.full}>Укомплектованность</span>
          <span className={styles.short} aria-hidden="true">
            Укомпл.
          </span>
        </>
      ) : (
        name
      )}
    </span>
  );
}
