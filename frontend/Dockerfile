FROM node:22-alpine AS build

WORKDIR /app

COPY package*.json ./
# ci, not install: package-lock.json is committed, but `npm install` is free to resolve
# differently and rewrite it, so the lockfile guaranteed nothing about what this image
# actually contained. That matters because production images are built on the VM, days
# after the dev box last built — anything that moved in between would land in prod without
# showing up in a diff. `npm ci` installs the lockfile exactly and fails if it disagrees
# with package.json, and is faster besides.
RUN npm ci

COPY . .
RUN npm run build

FROM nginx:alpine

COPY --from=build /app/dist/atlas-ang/browser /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
