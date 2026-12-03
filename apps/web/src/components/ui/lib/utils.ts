import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/* Project font sizes are named text-11 … text-32. tailwind-merge cannot tell
   them from colour utilities, so it treated "text-white text-12" as two
   colours and dropped the colour. Declaring the size group keeps
   "text-white" and "text-12" independent. */
const twMerge = extendTailwindMerge({
  extend: {
    classGroups: {
      "font-size": [
        { text: ["11", "12", "13", "14", "15", "16", "18", "20", "24", "26", "32"] },
      ],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}
