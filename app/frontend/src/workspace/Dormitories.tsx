import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';

import { api } from '../api/client';
import type { Dormitory } from '../api/client';
import { canEdit, useExchangePermissions } from '../auth/exchangePermissions';
import { useSession } from '../auth/SessionProvider';
import { CreateDormitoryDialog } from './dormitories/CreateDormitoryDialog';
import { DormitoryActions } from './dormitories/DormitoryActions';
import { ReportTemplatesPanel } from './dormitories/ReportTemplatesPanel';
import { WorkspaceIcon } from './WorkspaceIcon';
import styles from './Workspace.module.css';
import listStyles from './dormitories/Dormitories.module.css';

export function Dormitories(): JSX.Element {
  const permissions = useExchangePermissions();
  const { user } = useSession();
  const onlyOwnDormitories = user?.only_own_dormitories === true;
  const canCreate = canEdit(permissions, 'dormitories');
  const [dormitories, setDormitories] = useState<Dormitory[]>([]);
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [attempt, setAttempt] = useState(0);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [createdNotice, setCreatedNotice] = useState('');
  const createRef = useRef<HTMLButtonElement>(null);
  const activeDormitories = dormitories.filter((item) => !item.is_archived);
  const archivedDormitories = dormitories.filter((item) => item.is_archived);
  const onlyArchived = activeDormitories.length === 0 && archivedDormitories.length > 0;

  useEffect(() => {
    const controller = new AbortController();
    setStatus('loading');
    void api
      .dormitories(controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) {
          setDormitories(items);
          setStatus('ready');
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setStatus('error');
      });
    return () => controller.abort();
  }, [attempt]);

  function onCreated(dormitory: Dormitory): void {
    setDormitories((items) => [dormitory, ...items.filter((item) => item.id !== dormitory.id)]);
    setStatus('ready');
    setCreatedNotice(`Общежитие «${dormitory.name}» создано.`);
    setDialogOpen(false);
  }

  function onUpdated(updated: Dormitory): void {
    setDormitories((items) => items.map((item) => (item.id === updated.id ? updated : item)));
  }

  function renderDormitoryItem(dormitory: Dormitory): JSX.Element {
    return (
      <li
        key={dormitory.id}
        className={listStyles.dormitoryItem}
        data-testid={`dormitory-item-${dormitory.id}`}
      >
        <div
          className={listStyles.dormitoryCard}
          data-testid={`dormitory-card-${dormitory.id}`}
          data-snow-cap="true"
          data-archived={dormitory.is_archived ? 'true' : 'false'}
        >
          <Link to={`/cabinet/dormitories/${dormitory.id}`} className={listStyles.cardLink}>
            <span className={listStyles.cardIcon}>
              <WorkspaceIcon name="house" />
            </span>
            <div className={listStyles.cardCopy}>
              <h2 className={listStyles.clientName}>{dormitory.client_name}</h2>
              <p className={listStyles.dormitoryName}>{dormitory.name}</p>
              {dormitory.is_archived && <span className={listStyles.archiveBadge}>Архив</span>}
            </div>
            <span className={listStyles.cardArrow}>
              <WorkspaceIcon name="chevron" />
            </span>
          </Link>
          <p className={listStyles.curatorLine} data-testid={`dormitory-curator-${dormitory.id}`}>
            {dormitory.curator
              ? `Комендант: ${dormitory.curator.full_name}`
              : 'Комендант не назначен'}
          </p>
          <DormitoryActions dormitory={dormitory} onUpdated={onUpdated} />
        </div>
      </li>
    );
  }

  return (
    <section
      className={listStyles.page}
      aria-labelledby="dormitories-title"
      data-testid="dormitories-page"
    >
      <div className="page-head">
        <div>
          <p className={styles.eyebrow}>Рабочее пространство</p>
          <h1 id="dormitories-title" tabIndex={-1}>
            Общежития
          </h1>
          <p className={styles.subtitle}>Список общежитий</p>
        </div>
        {canCreate && (
          <button
            className="btn btn--primary"
            type="button"
            ref={createRef}
            data-testid="create-dormitory-button"
            disabled={status === 'loading'}
            onClick={() => {
              setCreatedNotice('');
              setDialogOpen(true);
            }}
          >
            <span aria-hidden="true">＋</span>Создать общежитие
          </button>
        )}
      </div>
      {createdNotice && (
        <p className={listStyles.success} role="status">
          {createdNotice}
        </p>
      )}
      {status === 'loading' && (
        <p className={listStyles.status} role="status">
          Загружаем общежития…
        </p>
      )}
      {status === 'error' && (
        <div className={listStyles.error} role="alert">
          <p>Не удалось загрузить список общежитий.</p>
          <button
            className={listStyles.retryButton}
            type="button"
            onClick={() => setAttempt((current) => current + 1)}
          >
            Повторить
          </button>
        </div>
      )}
      {status === 'ready' && dormitories.length === 0 && (
        <div className={styles['empty-state']} data-testid="dormitories-empty">
          <span className={styles['empty-state-icon']}>
            <WorkspaceIcon name="house" />
          </span>
          {onlyOwnDormitories ? (
            <>
              <h2>Общежития не назначены</h2>
              <p>
                Обратитесь к администратору организации — он назначит вас комендантом общежития.
              </p>
            </>
          ) : (
            <>
              <h2>Здесь появятся общежития</h2>
              <p>Создайте первое общежитие с помощью кнопки выше.</p>
            </>
          )}
        </div>
      )}
      {status === 'ready' && dormitories.length > 0 && (
        <>
          {onlyArchived ? (
            <p className={listStyles.archiveZero}>Активных общежитий нет — все в архиве.</p>
          ) : (
            activeDormitories.length > 0 && (
              <ul className={listStyles.grid} aria-label="Список общежитий">
                {activeDormitories.map(renderDormitoryItem)}
              </ul>
            )
          )}
          {archivedDormitories.length > 0 && (
            <details
              className={listStyles.archive}
              data-testid="dormitory-archive-section"
              open={onlyArchived}
            >
              <summary
                className={listStyles.archiveSummary}
                data-testid="dormitory-archive-summary"
              >
                <WorkspaceIcon name="chevron" />
                {`Архивные общежития (${archivedDormitories.length})`}
              </summary>
              <div className={listStyles.archiveBody}>
                <ul className={listStyles.grid} aria-label="Архивные общежития">
                  {archivedDormitories.map(renderDormitoryItem)}
                </ul>
              </div>
            </details>
          )}
        </>
      )}
      {status === 'ready' && <ReportTemplatesPanel />}
      {dialogOpen && (
        <CreateDormitoryDialog
          triggerRef={createRef}
          onClose={() => setDialogOpen(false)}
          onCreated={onCreated}
        />
      )}
    </section>
  );
}
