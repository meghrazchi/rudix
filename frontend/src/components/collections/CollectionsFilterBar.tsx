"use client";

import { Search, SlidersHorizontal } from "lucide-react";

import type { CollectionsPageController } from "@/components/collections/useCollectionsPage";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Input, Select } from "@/components/ui/Input";
import { Popover } from "@/components/ui/Popover";
import type { CollectionAccessPolicy } from "@/lib/api/collections";

/** Search and access in sight; the order of the list in a panel. */
export function CollectionsFilterBar({
  ctl,
}: {
  ctl: CollectionsPageController;
}) {
  const { tc } = ctl;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div className="relative w-full sm:w-72">
        <Search
          aria-hidden="true"
          className="text-app-ink-subtle pointer-events-none absolute start-3 top-1/2 h-4 w-4 -translate-y-1/2"
        />
        <Input
          type="search"
          aria-label={tc("filterPlaceholder")}
          value={ctl.nameSearch}
          onChange={(event) => ctl.setNameSearch(event.target.value)}
          placeholder={tc("filterPlaceholder")}
          className="ps-9!"
        />
      </div>
      <div className="w-44">
        <Field hideLabel label={tc("tableAccess")}>
          <Select
            value={ctl.accessFilter}
            onChange={(event) =>
              ctl.setAccessFilter(
                event.target.value as CollectionAccessPolicy | "all",
              )
            }
          >
            <option value="all">{tc("filterAllPolicies")}</option>
            <option value="org_wide">{tc("policyLabelOrgWide")}</option>
            <option value="admin_only">{tc("policyLabelAdminOnly")}</option>
            <option value="selected_roles">
              {tc("policyLabelSelectedRoles")}
            </option>
            <option value="selected_members">
              {tc("policyLabelSelectedMembers")}
            </option>
          </Select>
        </Field>
      </div>
      <div className="ms-auto sm:ms-0">
        <Popover
          label={tc("filters")}
          icon={<SlidersHorizontal aria-hidden="true" className="h-4 w-4" />}
        >
          <div className="w-64 p-4">
            <Field label={tc("sortBy")}>
              <Select
                value={ctl.sortBy}
                onChange={(event) =>
                  ctl.setSortBy(
                    event.target.value as "updated" | "name" | "docs",
                  )
                }
              >
                <option value="updated">{tc("sortLastUpdated")}</option>
                <option value="name">{tc("sortNameAZ")}</option>
                <option value="docs">{tc("sortDocCount")}</option>
              </Select>
            </Field>
          </div>
        </Popover>
      </div>
      {ctl.isFiltered ? (
        <Button variant="ghost" size="sm" onClick={ctl.clearFilters}>
          {tc("clearFilters")}
        </Button>
      ) : null}
    </div>
  );
}
