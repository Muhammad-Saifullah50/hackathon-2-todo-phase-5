"use client";

import { useState } from "react";
import { format } from "date-fns";
import { Calendar as CalendarIcon, Clock, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Calendar } from "@/components/ui/calendar";
import {
  Popover,
  PopoverContent,
  PopoverTrigger
} from "@/components/ui/popover";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

interface DateTimePickerProps {
  value: Date | null;
  onChange: (date: Date | null) => void;
  placeholder?: string;
  className?: string;
}

/**
 * Date and time picker component that allows users to select both date and time.
 * Combines a calendar for date selection and dropdowns for time selection.
 */
export function DateTimePicker({
  value,
  onChange,
  placeholder = "Select date and time",
  className,
}: DateTimePickerProps) {
  const [open, setOpen] = useState(false);

  // Extract hours and minutes from the current value or use defaults
  const currentHours = value ? value.getHours() : 9; // Default to 9 AM
  const currentMinutes = value ? value.getMinutes() : 0; // Default to 0 minutes

  // Generate hour options (24-hour format)
  const hourOptions = Array.from({ length: 24 }, (_, i) => ({
    value: i.toString().padStart(2, '0'),
    label: `${i.toString().padStart(2, '0')}h`,
  }));

  // Generate minute options (every 5 minutes)
  const minuteOptions = Array.from({ length: 12 }, (_, i) => {
    const minute = (i * 5).toString().padStart(2, '0');
    return {
      value: minute,
      label: `${minute}m`,
    };
  });

  const handleDateSelect = (date: Date | undefined) => {
    if (!date) {
      onChange(null);
      return;
    }

    // If there's already a time component, preserve it
    let newDate = new Date(date);
    if (value) {
      newDate.setHours(value.getHours());
      newDate.setMinutes(value.getMinutes());
      newDate.setSeconds(0);
      newDate.setMilliseconds(0);
    } else {
      // Set default time if no previous value
      newDate.setHours(currentHours);
      newDate.setMinutes(currentMinutes);
      newDate.setSeconds(0);
      newDate.setMilliseconds(0);
    }

    onChange(newDate);
  };

  const handleHourChange = (hour: string) => {
    if (!value) return;

    const newDate = new Date(value);
    newDate.setHours(parseInt(hour, 10));
    onChange(newDate);
  };

  const handleMinuteChange = (minute: string) => {
    if (!value) return;

    const newDate = new Date(value);
    newDate.setMinutes(parseInt(minute, 10));
    onChange(newDate);
  };

  const handleClear = (e: React.MouseEvent) => {
    e.stopPropagation();
    onChange(null);
  };

  // Get user's timezone
  const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          variant="outline"
          className={cn(
            "w-full justify-start text-left font-normal flex items-center gap-2",
            !value && "text-muted-foreground",
            className
          )}
        >
          <CalendarIcon className="h-4 w-4" />
          {value ? (
            <span className="flex-1 truncate">
              {format(value, "PPP p")} {/* Formats as "Month DD, YYYY h:mm a" */}
            </span>
          ) : (
            <span className="flex-1 truncate">{placeholder}</span>
          )}
          {value && (
            <X
              className="h-4 w-4 hover:text-destructive transition-colors ml-1"
              onClick={handleClear}
            />
          )}
        </Button>
      </PopoverTrigger>
      <PopoverContent className="w-auto p-4" align="start">
        <div className="grid grid-cols-1 gap-4">
          {/* Calendar for date selection */}
          <div>
            <Calendar
              mode="single"
              selected={value || undefined}
              onSelect={handleDateSelect}
              initialFocus
              className="rounded-md border"
            />
          </div>

          {/* Time selection controls */}
          <div className="flex items-center gap-3">
            <Clock className="h-4 w-4 text-muted-foreground" />
            <div className="flex items-center gap-2">
              <Select
                value={value ? value.getHours().toString().padStart(2, '0') : currentHours.toString().padStart(2, '0')}
                onValueChange={handleHourChange}
              >
                <SelectTrigger className="w-[80px] h-8">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {hourOptions.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <span className="text-muted-foreground">:</span>

              <Select
                value={value ? value.getMinutes().toString().padStart(2, '0') : currentMinutes.toString().padStart(2, '0')}
                onValueChange={handleMinuteChange}
              >
                <SelectTrigger className="w-[80px] h-8">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {minuteOptions.map((option) => (
                    <SelectItem key={option.value} value={option.value}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Timezone info */}
          <div className="text-xs text-muted-foreground pt-2 border-t">
            Timezone: {timezone}
          </div>
        </div>
      </PopoverContent>
    </Popover>
  );
}