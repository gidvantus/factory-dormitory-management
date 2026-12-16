import { forwardRef, useState } from 'react';
import type { ComponentPropsWithoutRef } from 'react';
import { formatWholeNumber } from '../../components/formatWholeNumber';

type Props = Omit<ComponentPropsWithoutRef<'input'>, 'value'> & {
  value: string;
  inferDecimal?: boolean;
};

// В ячейках без типа округляем явные дроби. Цифровые коды вроде «0012» остаются текстом.
const decimal = /^[+-]?(?:0|[1-9]\d*)?[.,]\d+$/;

export const WholeNumberInput = forwardRef<HTMLInputElement, Props>(function WholeNumberInput(
  { value, inferDecimal = false, onFocus, onBlur, ...props },
  ref,
) {
  const [focused, setFocused] = useState(false);
  const rounded = !focused && (!inferDecimal || decimal.test(value.trim()));
  return (
    <input
      {...props}
      ref={ref}
      value={rounded ? formatWholeNumber(value, false) : value}
      onFocus={(event) => {
        setFocused(true);
        onFocus?.(event);
      }}
      onBlur={(event) => {
        setFocused(false);
        onBlur?.(event);
      }}
    />
  );
});
