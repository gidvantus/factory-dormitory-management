import { useState } from 'react';
import type { Employee } from '../../api/personnel';
import { canView, useExchangePermissions } from '../../auth/exchangePermissions';
import { EmployeeProfileDialog } from './EmployeeProfileDialog';
import styles from './EmployeeCardLink.module.css';

export function EmployeeCardLink({
  employeeId,
  name,
  linkTestId,
  textTestId,
  className,
  onEmployeeChange,
}: {
  employeeId?: string | null;
  name: string;
  linkTestId?: string;
  textTestId?: string;
  className?: string;
  onEmployeeChange?: (employee: Employee) => void;
}): JSX.Element {
  const canOpen = canView(useExchangePermissions(), 'personnel_card');
  const [open, setOpen] = useState(false);
  if (!employeeId || !canOpen) {
    return (
      <span data-testid={textTestId} className={className}>
        {name}
      </span>
    );
  }
  return (
    <>
      <a
        href={`/cabinet/personnel?employee=${encodeURIComponent(employeeId)}`}
        data-testid={linkTestId}
        className={className ?? styles.link}
        title="Открыть карточку сотрудника"
        onClick={(event) => {
          if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
          event.preventDefault();
          setOpen(true);
        }}
      >
        {name}
      </a>
      {open && (
        <EmployeeProfileDialog
          employeeId={employeeId}
          onClose={() => setOpen(false)}
          onEmployeeChange={onEmployeeChange}
        />
      )}
    </>
  );
}
