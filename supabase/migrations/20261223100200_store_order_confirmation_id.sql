ALTER TABLE public.orders
    ADD COLUMN confirmation_id VARCHAR(36),
    ADD CONSTRAINT uq_orders_confirmation_id UNIQUE (confirmation_id);
