"use client";

import { useRef } from "react";
import axios from "axios";
import useSWRMutation from "swr/mutation";
import { createPOSOrder } from "../services";
import { POSCreateOrderSubmitValues, POSCreateOrderResponse } from "../usecases/pos";

async function postOrderFetcher(
  _key: string,
  { arg }: { arg: POSCreateOrderSubmitValues }
): Promise<POSCreateOrderResponse | undefined> {
  const response = await createPOSOrder(arg);
  return response ?? undefined;
}

export function useCreateOrder() {
  const { trigger, isMutating, error, reset } = useSWRMutation(
    "/checkout",
    postOrderFetcher
  );
  // True when the last failed submit never got a server response (WiFi/tunnel
  // drop). The order may still have been saved, so the UI should say "check first".
  const lastFailureWasNetworkRef = useRef(false);

  const createOrder = async (payload: POSCreateOrderSubmitValues) => {
    lastFailureWasNetworkRef.current = false;
    try {
      const response = await trigger(payload);
      return response;
    } catch (err) {
      lastFailureWasNetworkRef.current =
        axios.isAxiosError(err) && !err.response;
      console.error("Failed to create order:", err);
      return undefined;
    }
  };

  return {
    createOrder,
    isSubmitting: isMutating,
    isLastFailureNetworkError: () => lastFailureWasNetworkRef.current,
    error,
    reset,
  };
}