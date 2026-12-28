"use client";

import { useState, type ReactNode } from "react";
import { Pencil } from "lucide-react";

import { ErrorState } from "@/components/states/ErrorState";
import { ForbiddenState } from "@/components/states/ForbiddenState";
import { RateLimitState } from "@/components/states/RateLimitState";
import { PageContainer } from "@/components/templates";
import {
  Badge,
  Button,
  Checkbox,
  ConfirmDialog,
  Dialog,
  EmptyState,
  Field,
  FormSection,
  IconButton,
  Input,
  PageHeader,
  Select,
  Skeleton,
  StatusBadge,
  Switch,
  Textarea,
} from "@/components/ui";
import { GalleryData } from "@/components/dev/GalleryData";

function Example({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-app-border space-y-4 border-t pt-6">
      <h2 className="text-app-ink text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

/** Every shared component in its usual states (/dev/components, development only). */
export function ComponentGallery() {
  const [enabled, setEnabled] = useState(true);
  const [overlay, setOverlay] = useState<"dialog" | "confirm" | null>(null);
  const close = () => setOverlay(null);
  return (
    <PageContainer>
      <PageHeader
        title="Components"
        description="Shared application components. The guide is docs/09_FRONTEND_UI_DESIGN.md."
        status={<Badge tone="accent">Development</Badge>}
        actions={<Button variant="primary">Primary action</Button>}
      />
      <Example title="Buttons">
        <div className="flex flex-wrap items-center gap-3">
          <Button variant="primary">Primary</Button>
          <Button>Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Danger</Button>
          <Button size="sm">Small</Button>
          <Button loading>Saving</Button>
          <Button disabled>Disabled</Button>
          <Button href="/dev/components">Link</Button>
          <IconButton
            label="Edit"
            icon={<Pencil aria-hidden="true" className="h-4 w-4" />}
          />
        </div>
      </Example>
      <Example title="Status">
        <div className="flex flex-wrap gap-3">
          <StatusBadge tone="success" label="Ready" />
          <StatusBadge tone="warning" label="Needs attention" />
          <StatusBadge tone="danger" label="Failed" />
          <StatusBadge tone="neutral" label="Not connected" />
          <Badge>Owner</Badge>
        </div>
      </Example>
      <Example title="Form">
        <FormSection title="Profile" description="Shown to other members.">
          <Field label="Name" required>
            <Input defaultValue="Mia Keller" />
          </Field>
          <Field label="Email" error="Enter a full email address">
            <Input type="email" defaultValue="mia@" />
          </Field>
          <Field label="Role" hint="You can change it later.">
            <Select defaultValue="member">
              <option value="member">Member</option>
              <option value="admin">Admin</option>
            </Select>
          </Field>
          <Field label="Notes">
            <Textarea />
          </Field>
          <Checkbox label="Send an invitation" description="By email." />
          <Switch
            label="Weekly summary"
            description="Applies at once."
            checked={enabled}
            onCheckedChange={setEnabled}
          />
        </FormSection>
      </Example>
      <GalleryData />
      <Example title="Dialogs">
        <div className="flex gap-3">
          <Button onClick={() => setOverlay("dialog")}>Open dialog</Button>
          <Button onClick={() => setOverlay("confirm")}>Delete</Button>
        </div>
        <Dialog
          open={overlay === "dialog"}
          onClose={close}
          title="Invite people"
          description="They receive an email with a link."
          footer={<Button onClick={close}>Done</Button>}
        >
          <Field label="Email">
            <Input type="email" />
          </Field>
        </Dialog>
        <ConfirmDialog
          open={overlay === "confirm"}
          onClose={close}
          onConfirm={close}
          title="Delete collection"
          description="The documents stay. This cannot be undone."
          confirmLabel="Delete collection"
          typeToConfirm="Handbook"
        />
      </Example>
      <Example title="States">
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton rows={4} />
          <EmptyState
            title="No documents yet"
            description="Upload a file to ask questions about it."
            action={<Button variant="primary">Upload</Button>}
          />
          <ErrorState description="Try again in a moment." onRetry={close} />
          <ForbiddenState compact />
          <RateLimitState onRetry={close} />
        </div>
      </Example>
    </PageContainer>
  );
}
