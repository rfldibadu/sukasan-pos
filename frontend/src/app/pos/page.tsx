"use client";

import { useEffect, useRef, useState } from "react";
import { useSWRConfig } from "swr";
import {
  ChevronUp,
  Clock,
  CreditCard,
  ShoppingBag,
  X,
} from "lucide-react";
import { SearchBar } from "@/main/components/ui/search-bar";
import { QuantityStepper } from "@/main/components/ui/quantity-stepper";
import { useGetPosProducts } from "./_internal/hooks/use-get-pos-products";
import { POSProduct } from "./_internal/usecases/pos";

import { CategoryFilter } from "./_internal/components/category-filter";
import { ProductGrid } from "./_internal/components/product-grid";
import { CartSummary } from "./_internal/components/cart-summary";
import { ItemCustomizerModal } from "./_internal/modals/item-customizer-modal";
import { CheckoutModal } from "./_internal/modals/checkout-modal";
import { useCreateOrder } from "./_internal/hooks/use-create-orders";
import { isOrdersListKey } from "@/app/orders/_internal/hooks/use-orders";

// Shown when the submit never reached/returned from the server: the order may
// already be saved, so ask staff to check the Orders page before re-entering it.
const NETWORK_FAILURE_NOTICE =
  "Koneksi bermasalah — cek halaman Orders dulu sebelum mengulang pesanan.";

export interface POSCartItem {
  product: POSProduct;
  quantity: number;
  itemNotes?: string;
  selectedAddOns?: POSProduct[];
}

const POS_CART_STORAGE_KEY = "sukasan_pos_draft_cart_v1";

export default function POSPage() {
  const { products, categories, category, setCategory, refreshProducts } =
    useGetPosProducts();
  const { createOrder, isSubmitting, isLastFailureNetworkError } =
    useCreateOrder();
  const { mutate: globalMutate } = useSWRConfig();

  // Mark every cached orders list stale so the Orders page (and the managers'
  // notification bell) show the new order immediately instead of a cached list.
  const invalidateOrderLists = () => {
    void globalMutate(isOrdersListKey);
  };

  const [cart, setCart] = useState<POSCartItem[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [activeProduct, setActiveProduct] = useState<POSProduct | null>(null);
  const [isCheckoutOpen, setIsCheckoutOpen] = useState(false);
  const [isMobileCartOpen, setIsMobileCartOpen] = useState(false);
  const [toast, setToast] = useState<{
    text: string;
    type: "success" | "error" | "info";
  } | null>(null);

  // Form states
  const [customerName, setCustomerName] = useState("");
  const [orderType, setOrderType] = useState<"takeaway" | "dine_in">("dine_in");
  const [paymentMethod, setPaymentMethod] = useState<"qris" | "cash">("qris");
  const [cashReceived, setCashReceived] = useState<number>(0);
  const hasHydratedRef = useRef(false);

  // Restore draft POS cart & customer info on mount so page navigation keeps current items
  useEffect(() => {
    try {
      const saved = window.localStorage.getItem(POS_CART_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (Array.isArray(parsed.cart)) {
          setCart(parsed.cart);
        }
        if (typeof parsed.customerName === "string") {
          setCustomerName(parsed.customerName);
        }
        if (parsed.orderType === "takeaway" || parsed.orderType === "dine_in") {
          setOrderType(parsed.orderType);
        }
        if (parsed.paymentMethod === "qris" || parsed.paymentMethod === "cash") {
          setPaymentMethod(parsed.paymentMethod);
        }
      }
    } catch {
      // ignore corrupted storage
    } finally {
      hasHydratedRef.current = true;
    }
  }, []);

  // Persist draft POS cart & customer info whenever modified
  useEffect(() => {
    if (!hasHydratedRef.current) return;
    try {
      if (cart.length === 0 && !customerName.trim()) {
        window.localStorage.removeItem(POS_CART_STORAGE_KEY);
      } else {
        window.localStorage.setItem(
          POS_CART_STORAGE_KEY,
          JSON.stringify({ cart, customerName, orderType, paymentMethod })
        );
      }
    } catch {
      // ignore quota/storage errors
    }
  }, [cart, customerName, orderType, paymentMethod]);

  const showNotice = (
    text: string,
    type: "success" | "error" | "info" = "success"
  ) => {
    setToast({ text, type });
    setTimeout(() => setToast(null), 3200);
  };

  // Subtotal calculation factoring in selected add-ons for each cart item
  const subtotal = cart.reduce((sum, item) => {
    const addOnsCost =
      item.selectedAddOns?.reduce((aSum, addon) => aSum + addon.price, 0) || 0;
    return sum + (item.product.price + addOnsCost) * item.quantity;
  }, 0);

  const totalCount = cart.reduce((sum, item) => sum + item.quantity, 0);

  const changeAmount =
    paymentMethod === "cash" ? Math.max(0, cashReceived - subtotal) : 0;

  const handleAddToCart = (
    itemNoteInput: string,
    selectedAddOns?: POSProduct[]
  ) => {
    if (!activeProduct) return;

    setCart((prev) => [
      ...prev,
      {
        product: activeProduct,
        quantity: 1,
        itemNotes: itemNoteInput,
        selectedAddOns: selectedAddOns || [],
      },
    ]);
    showNotice(`Added ${activeProduct.name} to cart!`, "success");
    setActiveProduct(null);
  };

  const handleSetQuantity = (index: number, nextQuantity: number) => {
    setCart((prev) => {
      if (nextQuantity <= 0) return prev.filter((_, i) => i !== index);
      const updated = [...prev];
      updated[index] = { ...updated[index], quantity: nextQuantity };
      return updated;
    });
  };

  const clearPersistedDraft = () => {
    try {
      window.localStorage.removeItem(POS_CART_STORAGE_KEY);
    } catch {
      // ignore
    }
  };

  const handleClearCart = () => {
    setCart([]);
    clearPersistedDraft();
    showNotice("Cart cleared", "info");
  };

  // Open Bill (Simpan Antrean - Unpaid)
  const handleSaveOpenBill = async () => {
    if (cart.length === 0) return;

    const label =
      customerName.trim() ||
      (orderType === "dine_in" ? "Meja Dine-In" : "Takeaway Guest");

    const result = await createOrder({
      customer_name: label,
      order_type: orderType,
      payment_status: "unpaid",
      payment_method: null,
      discount_amount: 0,
      cash_amount_received: null,
      items: cart.map((item) => ({
        product_id: item.product.id,
        quantity: item.quantity,
        addon_ids: item.selectedAddOns?.map((a) => a.id) || [],
        item_notes: item.itemNotes || null,
      })),
    });

    if (result && result.status === "success") {
      showNotice(
        `Order sent to Barista Queue! [Open Bill: ${label}]`,
        "success"
      );
      setCart([]);
      setIsMobileCartOpen(false);
      setCustomerName("");
      clearPersistedDraft();
      refreshProducts();
      invalidateOrderLists();
    } else {
      showNotice(
        isLastFailureNetworkError()
          ? NETWORK_FAILURE_NOTICE
          : "Failed to save Open Bill. Check stock or server.",
        "error"
      );
    }
  };

  // Direct Pay Checkout (Bayar Sekarang - Paid)
  const handleCheckoutSubmit = async () => {
    if (cart.length === 0) return;

    const label =
      customerName.trim() ||
      (orderType === "dine_in" ? "Dine-In Guest" : "Takeaway Guest");

    const result = await createOrder({
      customer_name: label,
      order_type: orderType,
      payment_status: "paid",
      payment_method: paymentMethod,
      discount_amount: 0,
      cash_amount_received: paymentMethod === "cash" ? cashReceived : null,
      items: cart.map((item) => ({
        product_id: item.product.id,
        quantity: item.quantity,
        addon_ids: item.selectedAddOns?.map((a) => a.id) || [],
        item_notes: item.itemNotes || null,
      })),
    });

    if (result && result.status === "success") {
      showNotice(
        "Payment received! Order sent to kitchen queue.",
        "success"
      );
      setCart([]);
      setIsCheckoutOpen(false);
      setIsMobileCartOpen(false);
      setCustomerName("");
      setCashReceived(0);
      clearPersistedDraft();
      refreshProducts();
      invalidateOrderLists();
    } else {
      showNotice(
        isLastFailureNetworkError()
          ? NETWORK_FAILURE_NOTICE
          : "Failed to submit order. Please check input or stock.",
        "error"
      );
    }
  };

  return (
    <div className="space-y-4 pb-28 md:pb-8">
      {/* Toast Notification */}
      {toast && (
        <div
          className={`fixed bottom-20 right-4 z-50 px-4 py-2.5 rounded-xl text-xs font-semibold shadow-lg text-white transition-all ${
            toast.type === "error"
              ? "bg-rose-600"
              : toast.type === "info"
              ? "bg-slate-900"
              : "bg-emerald-600"
          }`}
        >
          {toast.text}
        </div>
      )}

      {/* Top Sub-bar: Order Type Switcher & Mobile Cart Trigger */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-slate-900">POS Register</h2>
          <p className="text-xs text-slate-500">
            Select items for Open Bill queue or direct checkout
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex bg-slate-200/70 p-0.5 rounded-xl text-xs font-semibold">
            <button
              type="button"
              onClick={() => setOrderType("dine_in")}
              className={`px-3 py-1.5 rounded-lg transition-all cursor-pointer ${
                orderType === "dine_in"
                  ? "bg-white shadow-2xs text-amber-800 font-bold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Dine-In
            </button>
            <button
              type="button"
              onClick={() => setOrderType("takeaway")}
              className={`px-3 py-1.5 rounded-lg transition-all cursor-pointer ${
                orderType === "takeaway"
                  ? "bg-white shadow-2xs text-amber-800 font-bold"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Takeaway
            </button>
          </div>
        </div>
      </div>

      {/* Main Grid */}
      <div className="grid grid-cols-1 md:grid-cols-12 gap-5 items-start">
        {/* Left Column: Search, Categories & Product Grid */}
        <div className="md:col-span-7 lg:col-span-8 space-y-4">
          {/* Search Bar */}
          <SearchBar
            value={searchQuery}
            onChange={setSearchQuery}
            placeholder="Search menu items..."
          />

          {/* Category Chips */}
          <CategoryFilter
            categories={categories}
            selectedCategory={category}
            onSelectCategory={setCategory}
          />

          {/* Product Grid */}
          <ProductGrid
            products={products}
            searchQuery={searchQuery}
            onSelectProduct={setActiveProduct}
          />
        </div>

        {/* Right Column: Desktop Cart Panel */}
        <div className="hidden md:block md:col-span-5 lg:col-span-4">
          <CartSummary
            cart={cart}
            subtotal={subtotal}
            customerName={customerName}
            setCustomerName={setCustomerName}
            isSubmitting={isSubmitting}
            onSetQuantity={handleSetQuantity}
            onClearCart={handleClearCart}
            onSaveOpenBill={handleSaveOpenBill}
            onProceedCheckout={() => setIsCheckoutOpen(true)}
          />
        </div>
      </div>

      {/* Mobile Bottom Floating Cart Bar (Realme Note 50) */}
      <div className="md:hidden fixed bottom-14 inset-x-0 p-3 z-30">
        <button
          type="button"
          onClick={() => setIsMobileCartOpen(true)}
          className="w-full bg-slate-900 text-white p-3 rounded-2xl shadow-xl flex items-center justify-between"
        >
          <div className="flex items-center gap-2 text-xs font-semibold">
            <span className="w-6 h-6 rounded-full bg-amber-600 flex items-center justify-center text-[11px] font-bold">
              {totalCount}
            </span>
            <span>View Order</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="font-mono font-bold text-amber-400 text-sm">
              Rp {subtotal.toLocaleString("id-ID")}
            </span>
            <ChevronUp className="w-4 h-4" />
          </div>
        </button>
      </div>

      {/* Mobile Cart Drawer */}
      {isMobileCartOpen && (
        <div className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-end justify-center md:hidden">
          <div className="bg-white rounded-t-3xl max-w-lg w-full max-h-[85vh] overflow-y-auto p-5 space-y-4 shadow-2xl">
            <div className="w-12 h-1 bg-slate-200 rounded-full mx-auto" />
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <h3 className="font-bold text-slate-900 text-base">
                Current Cart ({totalCount} items)
              </h3>
              <button
                type="button"
                onClick={() => setIsMobileCartOpen(false)}
                className="p-1 text-slate-400 hover:text-slate-600"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div>
              <label className="text-xs font-semibold text-slate-700">
                Customer / Table (Open Bill ID)
              </label>
              <input
                type="text"
                value={customerName}
                onChange={(e) => setCustomerName(e.target.value)}
                placeholder="e.g. Meja 04 - Budi / Takeaway"
                className="w-full mt-1 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs text-slate-900 placeholder:text-slate-400 focus:bg-white focus:outline-none focus:border-amber-600 transition-colors"
              />
            </div>

            <div className="space-y-3 max-h-60 overflow-y-auto">
              {cart.length === 0 ? (
                <div className="py-8 text-center text-slate-400 space-y-1">
                  <ShoppingBag className="w-8 h-8 mx-auto opacity-30" />
                  <p className="text-xs">
                    Cart is empty. Tap any product to add.
                  </p>
                </div>
              ) : (
                cart.map((item, idx) => {
                  const addOnsCost =
                    item.selectedAddOns?.reduce((s, a) => s + a.price, 0) || 0;
                  const lineTotal =
                    (item.product.price + addOnsCost) * item.quantity;
                  return (
                    <div
                      key={`${item.product.id}-${idx}`}
                      className="flex items-start justify-between text-xs border-b border-slate-100 pb-2.5"
                    >
                      <div className="space-y-0.5">
                        <p className="font-bold text-slate-900">
                          {item.product.name}
                        </p>
                        {item.itemNotes && (
                          <p className="text-[10px] text-slate-500">
                            {item.itemNotes}
                          </p>
                        )}
                        <div className="mt-1">
                          <QuantityStepper
                            value={item.quantity}
                            min={0}
                            onChange={(nextQty) => handleSetQuantity(idx, nextQty)}
                          />
                        </div>
                      </div>
                      <div className="text-right">
                        <span className="font-mono font-bold text-slate-900">
                          Rp {lineTotal.toLocaleString("id-ID")}
                        </span>
                      </div>
                    </div>
                  );
                })
              )}
            </div>

            <div className="pt-2 space-y-2 border-t border-slate-100">
              <div className="flex justify-between text-base font-bold text-slate-900">
                <span>Total</span>
                <span className="font-mono text-amber-800">
                  Rp {subtotal.toLocaleString("id-ID")}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-2 pt-1">
                <button
                  type="button"
                  disabled={cart.length === 0 || isSubmitting}
                  onClick={handleSaveOpenBill}
                  className="w-full py-3 bg-amber-100 hover:bg-amber-200 border border-amber-300 text-amber-900 rounded-xl text-xs font-bold flex items-center justify-center gap-1 transition-colors disabled:opacity-50"
                >
                  <Clock className="w-4 h-4 text-amber-800" />
                  <span>{isSubmitting ? "Menyimpan..." : "Open Bill"}</span>
                </button>
                <button
                  type="button"
                  disabled={cart.length === 0 || isSubmitting}
                  onClick={() => {
                    setIsMobileCartOpen(false);
                    setIsCheckoutOpen(true);
                  }}
                  className="w-full py-3 bg-amber-700 hover:bg-amber-800 text-white rounded-xl text-xs font-bold flex items-center justify-center gap-1 transition-colors disabled:opacity-50"
                >
                  <CreditCard className="w-4 h-4" />
                  <span>Bayar Sekarang</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Item Customizer Modal */}
      {activeProduct && (
        <ItemCustomizerModal
          product={activeProduct}
          onClose={() => setActiveProduct(null)}
          onAddToCart={handleAddToCart}
        />
      )}

      {/* Checkout Modal */}
      <CheckoutModal
        isOpen={isCheckoutOpen}
        subtotal={subtotal}
        customerName={customerName}
        setCustomerName={setCustomerName}
        orderType={orderType}
        setOrderType={setOrderType}
        paymentMethod={paymentMethod}
        setPaymentMethod={setPaymentMethod}
        cashReceived={cashReceived}
        setCashReceived={setCashReceived}
        changeAmount={changeAmount}
        isSubmitting={isSubmitting}
        onClose={() => setIsCheckoutOpen(false)}
        onSubmit={handleCheckoutSubmit}
      />
    </div>
  );
}
