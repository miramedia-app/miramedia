"use client";

import { useQuery } from "@tanstack/react-query";
import { getSystemSettings } from "@/lib/api/gen/endpoints/system/system";
import type { CodecOptionSchema, QualityOptionSchema } from "@/lib/api/gen/models";

export type QualityOption = QualityOptionSchema;
export type CodecOption = CodecOptionSchema;

type QualityCodecData = {
  qualityOptions: QualityOption[];
  codecOptions: CodecOption[];
};

export function useQualityCodecOptions() {
  return useQuery({
    queryKey: ["system", "settings"],
    queryFn: async ({ signal }) => {
      return getSystemSettings({ signal });
    },
    staleTime: 5 * 60 * 1000,
    select: (data): QualityCodecData => ({
      qualityOptions: (data?.indexers?.quality_options as QualityOption[]) ?? [],
      codecOptions: (data?.indexers?.codec_options as CodecOption[]) ?? [],
    }),
  });
}
