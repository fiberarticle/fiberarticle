import * as React from "react";
import {
  Button as RadixButton,
  IconButton as RadixIconButton,
} from "@radix-ui/themes";
import { MatrixLoader } from "@/components/ui/matrix-loader";
import { cn } from "@/lib/utils";

/*
 * Radix's buttons with the app's own loading sign. While a button works, the
 * loader stands in its middle and the words stay in place unseen, so it never
 * changes its size.
 */
function busy(loading: boolean | undefined, children: React.ReactNode) {
  if (!loading) return children;
  return (
    <>
      <span className="invisible inline-flex items-center gap-[inherit]">{children}</span>
      <span className="absolute inset-0 flex items-center justify-center">
        <MatrixLoader variant="orbit" label="Loading" />
      </span>
    </>
  );
}

/* Not "disabled": that would wash out the colour and hide the loader. It
 * takes no click and sends no form instead. */
const WORKING = {
  "aria-busy": true,
  "aria-disabled": true,
  onClick: (e: React.MouseEvent) => e.preventDefault(),
} as const;

type Base = { loading?: boolean };

export function Button({
  loading,
  disabled,
  className,
  children,
  ...props
}: Omit<React.ComponentProps<typeof RadixButton>, "loading"> & Base) {
  return (
    <RadixButton
      {...props}
      {...(loading && WORKING)}
      className={cn("relative", loading && "pointer-events-none", className)}
      disabled={disabled && !loading}
    >
      {props.asChild ? children : busy(loading, children)}
    </RadixButton>
  );
}

export function IconButton({
  loading,
  disabled,
  className,
  children,
  ...props
}: Omit<React.ComponentProps<typeof RadixIconButton>, "loading"> & Base) {
  return (
    <RadixIconButton
      {...props}
      {...(loading && WORKING)}
      className={cn("relative", loading && "pointer-events-none", className)}
      disabled={disabled && !loading}
    >
      {props.asChild ? children : busy(loading, children)}
    </RadixIconButton>
  );
}
