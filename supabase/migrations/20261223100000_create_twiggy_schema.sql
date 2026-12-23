-- Initial Twiggy schema, equivalent to Alembic revision b21edb7ba6b3.

CREATE TABLE public.rate_buckets (
    key VARCHAR(64) NOT NULL,
    count INTEGER NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (key)
);

CREATE INDEX ix_rate_buckets_expires_at ON public.rate_buckets (expires_at);

CREATE TABLE public.restaurants (
    id VARCHAR(16) NOT NULL,
    name VARCHAR NOT NULL,
    city VARCHAR NOT NULL,
    cuisine VARCHAR NOT NULL,
    description VARCHAR NOT NULL,
    lat DOUBLE PRECISION NOT NULL,
    lng DOUBLE PRECISION NOT NULL,
    rating DOUBLE PRECISION NOT NULL,
    open_hours VARCHAR NOT NULL,
    is_open BOOLEAN NOT NULL,
    price_band INTEGER NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_restaurants_city ON public.restaurants (city);

CREATE TABLE public.users (
    id VARCHAR(36) NOT NULL,
    email VARCHAR(320),
    password_hash VARCHAR,
    name VARCHAR NOT NULL,
    city VARCHAR NOT NULL,
    diet VARCHAR NOT NULL,
    allergens JSON NOT NULL,
    budget INTEGER,
    address VARCHAR,
    lat DOUBLE PRECISION,
    lng DOUBLE PRECISION,
    expires_at TIMESTAMP WITH TIME ZONE,
    profile_revision INTEGER NOT NULL,
    cart_revision INTEGER NOT NULL,
    order_limit INTEGER,
    chat_history JSON NOT NULL,
    pending_preview JSON,
    PRIMARY KEY (id),
    UNIQUE (email)
);

CREATE INDEX ix_users_expires_at ON public.users (expires_at);

CREATE TABLE public.confirmations (
    id VARCHAR(36) NOT NULL,
    user_id VARCHAR(36) NOT NULL,
    cart_revision INTEGER NOT NULL,
    profile_revision INTEGER NOT NULL,
    quoted_total INTEGER NOT NULL,
    stage INTEGER NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    consumed BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

CREATE INDEX ix_confirmations_expires_at ON public.confirmations (expires_at);

CREATE INDEX ix_confirmations_user_id ON public.confirmations (user_id);

CREATE TABLE public.credentials (
    digest VARCHAR(64) NOT NULL,
    user_id VARCHAR(36) NOT NULL,
    kind VARCHAR NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (digest),
    FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

CREATE INDEX ix_credentials_expires_at ON public.credentials (expires_at);

CREATE INDEX ix_credentials_user_id ON public.credentials (user_id);

CREATE TABLE public.dishes (
    id VARCHAR(16) NOT NULL,
    restaurant_id VARCHAR(16) NOT NULL,
    name VARCHAR NOT NULL,
    veg_type VARCHAR NOT NULL,
    jain_friendly BOOLEAN NOT NULL,
    spice_level INTEGER NOT NULL,
    allergens JSON NOT NULL,
    price INTEGER NOT NULL,
    prep_minutes INTEGER NOT NULL,
    rating DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(restaurant_id) REFERENCES public.restaurants (id)
);

CREATE INDEX ix_dishes_restaurant_id ON public.dishes (restaurant_id);

CREATE TABLE public.orders (
    id VARCHAR(36) NOT NULL,
    user_id VARCHAR(36) NOT NULL,
    restaurant_id VARCHAR(16) NOT NULL,
    restaurant_name VARCHAR NOT NULL,
    items JSON NOT NULL,
    total INTEGER NOT NULL,
    eta_minutes INTEGER NOT NULL,
    status VARCHAR NOT NULL,
    timeline JSON NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(restaurant_id) REFERENCES public.restaurants (id),
    FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

CREATE INDEX ix_orders_status ON public.orders (status);

CREATE INDEX ix_orders_user_id ON public.orders (user_id);

CREATE TABLE public.cart_lines (
    user_id VARCHAR(36) NOT NULL,
    dish_id VARCHAR(16) NOT NULL,
    quantity INTEGER NOT NULL,
    PRIMARY KEY (user_id, dish_id),
    CONSTRAINT cart_quantity_range CHECK (quantity BETWEEN 1 AND 99),
    FOREIGN KEY(dish_id) REFERENCES public.dishes (id),
    FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE
);

-- Twiggy accesses these tables through its PostgreSQL connection.
ALTER TABLE public.rate_buckets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.restaurants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.users ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.confirmations ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.credentials ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.dishes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.orders ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.cart_lines ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE
    public.rate_buckets,
    public.restaurants,
    public.users,
    public.confirmations,
    public.credentials,
    public.dishes,
    public.orders,
    public.cart_lines
FROM PUBLIC, anon, authenticated, service_role;
